"""llm-gateway: an OpenAI compatible LLM gateway proxy.

A client sends a chat request with a team API key. The gateway
authenticates the team, enforces its rate limit and token budget, routes
to a provider, fails over to the next provider on error, and records
usage and metrics.
"""

import hmac
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import metrics as metrics_mod
from .auth import GatewayDB
from .budgets import cost_estimate, estimate_prompt_tokens, period_usage, remaining_budget
from .config import load_settings
from .providers import AnthropicProvider, MockProvider, OllamaProvider, OpenAIProvider
from .providers.base import ProviderError
from .ratelimit import create_limiter
from .router import Router, load_routing
from .tracing import setup_tracing, span


class Message(BaseModel):
    role: str
    content: str


class ChatRequest(BaseModel):
    model: str
    messages: list[Message]
    max_tokens: int = Field(default=256, ge=1, le=4096)
    temperature: float = Field(default=1.0, ge=0.0, le=2.0)


class TeamCreate(BaseModel):
    name: str
    budget_tokens: int = Field(ge=0)
    budget_period: str = "monthly"
    rate_refill: float | None = None
    rate_burst: int | None = None


def _extract_key(x_api_key: str | None, authorization: str | None):
    if x_api_key:
        return x_api_key
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:]
    return None


def _is_admin(settings, x_admin_key: str | None, authorization: str | None):
    candidate = x_admin_key or _extract_key(None, authorization)
    if not candidate:
        return False
    return hmac.compare_digest(candidate, settings.admin_api_key)


def create_app(settings=None, providers=None, routes=None, limiter=None,
               db=None, seed_demo=True):
    settings = settings or load_settings()
    app = FastAPI(title="llm-gateway", version="0.1.0")

    @asynccontextmanager
    async def lifespan(_app):
        _app.state.settings = settings
        _app.state.db = db or GatewayDB(settings.database_path)
        if seed_demo:
            _app.state.db.seed_demo_teams()
        if limiter is not None:
            _app.state.limiter = limiter
            _app.state.limiter_backend = "injected"
        else:
            _app.state.limiter, _app.state.limiter_backend = await create_limiter(settings)
        _app.state.routes = routes if routes is not None else load_routing(settings.routing_path)
        if providers is not None:
            _app.state.providers = providers
        else:
            built = {}
            if settings.openai_api_key:
                built["openai"] = OpenAIProvider(settings.openai_api_key)
            if settings.anthropic_api_key:
                built["anthropic"] = AnthropicProvider(settings.anthropic_api_key)
            built["ollama"] = OllamaProvider(settings.ollama_base_url)
            built["mock"] = MockProvider(fail_count=settings.mock_fail_count)
            built["mock-flaky"] = MockProvider(
                fail_count=settings.mock_flaky_fail_count, instance_name="mock-flaky")
            built["mock-dead"] = MockProvider(
                always_fail=settings.mock_dead_always_fail, instance_name="mock-dead")
            _app.state.providers = built
        _app.state.router = Router(
            _app.state.providers, _app.state.routes,
            on_failover=lambda p, m: metrics_mod.FAILOVERS.labels(provider=p, model=m).inc(),
            on_provider_error=lambda p: metrics_mod.PROVIDER_ERRORS.labels(provider=p).inc(),
        )
        _app.state.tracer = setup_tracing(settings.otel_endpoint)
        yield

    app.router.lifespan_context = lifespan

    @app.get("/health")
    async def health(request: Request):
        providers = {}
        for name in ("openai", "anthropic", "ollama", "mock"):
            if name == "openai":
                configured = bool(request.app.state.settings.openai_api_key)
            elif name == "anthropic":
                configured = bool(request.app.state.settings.anthropic_api_key)
            else:
                configured = True
            providers[name] = {"configured": configured}
        return {
            "status": "ok",
            "budget_store": "sqlite",
            "rate_limiter": request.app.state.limiter_backend,
            "providers": providers,
        }

    @app.get("/metrics")
    async def metrics():
        return metrics_mod.metrics_response()

    @app.post("/v1/chat/completions")
    async def chat_completions(
        request: Request, body: ChatRequest,
        x_api_key: str | None = Header(default=None),
        authorization: str | None = Header(default=None),
    ):
        started = time.monotonic()
        state = request.app.state
        settings = state.settings
        key = _extract_key(x_api_key, authorization)
        if not key:
            metrics_mod.REQUESTS.labels(
                team="unknown", model=body.model, provider="none",
                status="401").inc()
            raise HTTPException(status_code=401, detail="missing API key")
        team = state.db.get_team_by_key(key)
        if team is None:
            metrics_mod.REQUESTS.labels(
                team="unknown", model=body.model, provider="none",
                status="401").inc()
            raise HTTPException(status_code=401, detail="invalid API key")
        team_label = team["name"]

        def record(status, provider="none"):
            metrics_mod.REQUESTS.labels(
                team=team_label, model=body.model, provider=provider,
                status=status).inc()
            metrics_mod.DURATION.labels(team=team_label, model=body.model).observe(
                time.monotonic() - started)

        if body.model not in state.routes:
            record("400")
            raise HTTPException(status_code=400, detail=f"unknown model: {body.model}")

        refill = team["rate_refill"] if team["rate_refill"] is not None else settings.rate_refill_per_sec
        burst = team["rate_burst"] if team["rate_burst"] is not None else settings.rate_burst
        team_bucket = f"team:{team['id']}"
        model_bucket = f"team:{team['id']}:{body.model}"
        # Per team bucket first, then the per team plus model bucket.
        if not await state.limiter.allow(team_bucket, refill=refill, burst=burst):
            wait = await state.limiter.retry_after(team_bucket, refill=refill, burst=burst)
            metrics_mod.RATE_LIMITED.labels(team=team_label).inc()
            record("429")
            return JSONResponse(
                status_code=429,
                content={"error": {"message": "rate limit exceeded", "type": "rate_limit"}},
                headers={"Retry-After": str(int(wait))},
            )
        if not await state.limiter.allow(model_bucket, refill=refill, burst=burst):
            wait = await state.limiter.retry_after(model_bucket, refill=refill, burst=burst)
            metrics_mod.RATE_LIMITED.labels(team=team_label).inc()
            record("429")
            return JSONResponse(
                status_code=429,
                content={"error": {"message": "rate limit exceeded", "type": "rate_limit"}},
                headers={"Retry-After": str(int(wait))},
            )

        estimated = estimate_prompt_tokens([m.model_dump() for m in body.messages]) + body.max_tokens
        remaining = remaining_budget(state.db, team)
        if estimated > remaining:
            metrics_mod.BUDGET_REJECTED.labels(team=team_label).inc()
            record("402")
            return JSONResponse(
                status_code=402,
                content={"error": {
                    "message": f"token budget exceeded: request needs about {estimated} tokens, "
                               f"{remaining} remain for this period",
                    "type": "budget_exceeded"}},
            )

        with span(state.tracer, "gateway.chat",
                  {"team": team_label, "model": body.model}):
            try:
                with span(state.tracer, "provider.attempt",
                          {"model": body.model}):
                    response, serving, attempts = await state.router.route(
                        body.model,
                        [m.model_dump() for m in body.messages],
                        body.max_tokens, body.temperature)
            except ProviderError as exc:
                record("502", provider=exc.provider)
                return JSONResponse(
                    status_code=502,
                    content={"error": {
                        "message": f"all providers failed: {exc.message}",
                        "type": "provider_error"}},
                )

        usage = response.get("usage", {})
        prompt_tokens = usage.get("prompt_tokens", 0)
        completion_tokens = usage.get("completion_tokens", 0)
        cost = cost_estimate(body.model, prompt_tokens, completion_tokens,
                             settings.price_table)
        state.db.record_usage(team["id"], body.model, serving,
                              prompt_tokens, completion_tokens, cost)
        record("200", provider=serving)
        latency_ms = round((time.monotonic() - started) * 1000, 2)
        response["gateway"] = {
            "provider": serving,
            "attempts": attempts,
            "latency_ms": latency_ms,
        }
        return response

    @app.get("/admin/teams")
    async def list_teams(request: Request,
                         x_admin_key: str | None = Header(default=None),
                         authorization: str | None = Header(default=None)):
        if not _is_admin(request.app.state.settings, x_admin_key, authorization):
            raise HTTPException(status_code=401, detail="admin key required")
        teams = []
        for team in request.app.state.db.list_teams():
            usage = period_usage(request.app.state.db, team["id"], team["budget_period"])
            teams.append({**team, "usage_this_period": usage,
                          "remaining_tokens": remaining_budget(request.app.state.db, team)})
        return {"teams": teams}

    @app.post("/admin/teams")
    async def create_team(request: Request, body: TeamCreate,
                          x_admin_key: str | None = Header(default=None),
                          authorization: str | None = Header(default=None)):
        if not _is_admin(request.app.state.settings, x_admin_key, authorization):
            raise HTTPException(status_code=401, detail="admin key required")
        team, key = request.app.state.db.create_team(
            body.name, body.budget_tokens, body.budget_period,
            rate_refill=body.rate_refill, rate_burst=body.rate_burst)
        public = {k: v for k, v in team.items() if k != "api_key_hash"}
        return {**public, "api_key": key}

    @app.get("/admin/usage")
    async def usage(request: Request, team_id: int | None = None,
                    x_admin_key: str | None = Header(default=None),
                    authorization: str | None = Header(default=None)):
        if not _is_admin(request.app.state.settings, x_admin_key, authorization):
            raise HTTPException(status_code=401, detail="admin key required")
        db = request.app.state.db
        if team_id is not None:
            rows = db.get_usage(team_id=team_id)
            totals = {
                "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
                "completion_tokens": sum(r["completion_tokens"] for r in rows),
                "total_tokens": sum(r["prompt_tokens"] + r["completion_tokens"] for r in rows),
                "cost_usd_estimate": round(sum(r["cost_usd"] for r in rows), 6),
                "calls": len(rows),
            }
            return {"team_id": team_id, "totals": totals, "rows": rows}
        summaries = []
        for team in db.list_teams():
            rows = db.get_usage(team_id=team["id"])
            summaries.append({
                "team_id": team["id"],
                "team_name": team["name"],
                "prompt_tokens": sum(r["prompt_tokens"] for r in rows),
                "completion_tokens": sum(r["completion_tokens"] for r in rows),
                "total_tokens": sum(r["prompt_tokens"] + r["completion_tokens"] for r in rows),
                "cost_usd_estimate": round(sum(r["cost_usd"] for r in rows), 6),
                "calls": len(rows),
            })
        return {"teams": summaries}

    @app.get("/admin/providers")
    async def list_providers(request: Request,
                             x_admin_key: str | None = Header(default=None),
                             authorization: str | None = Header(default=None)):
        if not _is_admin(request.app.state.settings, x_admin_key, authorization):
            raise HTTPException(status_code=401, detail="admin key required")
        state = request.app.state
        configured = {}
        for name in ("openai", "anthropic", "ollama", "mock"):
            if name == "openai":
                configured[name] = bool(state.settings.openai_api_key)
            elif name == "anthropic":
                configured[name] = bool(state.settings.anthropic_api_key)
            else:
                configured[name] = True
        return {"providers": configured, "fallback_chains": state.routes}

    return app


app = create_app()
