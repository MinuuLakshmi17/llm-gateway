# llm-gateway

![Tests](https://img.shields.io/badge/tests-39%20passing-brightgreen)
![Python](https://img.shields.io/badge/python-3.12-blue)
![License](https://img.shields.io/badge/license-MIT-green)

<p align="justify">
An OpenAI compatible LLM gateway proxy with per team budgets, token bucket rate limiting, provider failover, and full observability. One key per team, one budget per team, one place where every model call is authenticated, counted, and measured.
</p>

## The problem

<p align="justify">
A team that calls LLM providers directly ends up with the same four problems every time. First, the API key is shared, so nobody can tell which team spent what. Second, there is no ceiling, so one runaway script can burn a month of budget in an afternoon. Third, one provider outage takes the whole product down, because the client code talks to exactly one provider. Fourth, nobody can answer the simple questions: how many calls did we make, which model did we use, how long did each call take, and how often did we fail over. This gateway exists to answer those questions and to fix the first three problems in one service.
</p>

## What it is

<p align="justify">
<code>llm-gateway</code> is a FastAPI service that speaks the OpenAI chat completions API on the front and talks to OpenAI, Anthropic, Ollama, or a built in Mock provider on the back. A client sends a chat request with a team API key. The gateway authenticates the team, enforces its rate limit and its token budget, routes the request to a provider, fails over to the next provider on error, records the usage, and exposes the whole story as Prometheus metrics and OpenTelemetry traces.
</p>

<p align="justify">
What it does, in one list:
</p>

* Authenticates every request by team API key, sent as the `X-API-Key` header or as a Bearer token.
* Enforces a token bucket rate limit per team and per team plus model, backed by Redis when Redis is available and by an in memory bucket when it is not.
* Enforces a token budget per team per period, and rejects with HTTP 402 when a request would exceed the budget that remains.
* Routes each model through an ordered provider chain from `routing.yaml`, and fails over on provider errors.
* Records every call in SQLite: team, model, provider, prompt and completion tokens, and a cost estimate.
* Exposes Prometheus metrics at `/metrics` and OpenTelemetry spans for every request and every provider attempt.
* Ships an admin API for creating teams, listing budgets and usage, and inspecting provider chains.
* Ships a Grafana dashboard definition and a Docker Compose stack for the full deployment.

<p align="justify">
What it is not: it is not a model host, not a fine tuning service, and not a replacement for the providers themselves. It is the front door in front of them.
</p>

## Quickstart

<p align="justify">
The quickstart below works end to end with the demo teams. No real provider key is needed, because the demo models route to the Mock provider.
</p>

```bash
git clone https://github.com/MinuuLakshmi17/llm-gateway.git
cd llm-gateway
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000
```

<p align="justify">
Two demo teams are seeded on first startup. Demo Alpha has a 100000 token monthly budget and the key <code>demo-alpha-key</code>. Demo Beta has a 50000 token monthly budget and the key <code>demo-beta-key</code>. These keys are for local demos only and must never be used in any real deployment.
</p>

```bash
curl -s http://127.0.0.1:8000/health
curl -s -X POST http://127.0.0.1:8000/v1/chat/completions \
  -H "X-API-Key: demo-alpha-key" -H "Content-Type: application/json" \
  -d '{"model":"mock-echo","messages":[{"role":"user","content":"hello gateway"}],"max_tokens":64,"temperature":0}'
```

<p align="justify">
The first call answers with the gateway status. The second call answers with a chat completion plus a <code>gateway</code> object naming the serving provider, the number of attempts, and the latency in milliseconds. The latency value is measured on each call, so it changes from call to call. In the smoke run below it measured 1.04 ms for the Mock provider, which runs in process.
</p>

## Architecture

```mermaid
flowchart LR
    Client[Client] -->|X-API-Key| GW[FastAPI gateway]
    GW --> Auth[Auth: teams in SQLite]
    GW --> RL[Token bucket: Redis or in memory]
    GW --> Bud[Budgets: SQLite usage]
    GW --> RT[Router: routing.yaml]
    RT --> OAI[OpenAI]
    RT --> ANT[Anthropic]
    RT --> OLL[Ollama]
    RT --> MCK[Mock]
    GW --> DB[(SQLite: teams + usage)]
    GW --> MET[Prometheus /metrics]
    GW --> TR[OpenTelemetry spans]
```

<p align="justify">
A request flows through the gateway in a fixed order. Auth runs first, so an unknown key never reaches a provider and never consumes budget. Rate limiting runs second, so a hot client is stopped before any work is done. Budget enforcement runs third, so a request that would exceed the remaining budget is rejected before any provider is called. Routing runs last, so only a request that has passed every gate reaches a provider. Usage is recorded after a successful call, and metrics are recorded for every outcome, including rejections.
</p>

<p align="justify">
Component by component:
</p>

* <code>app/main.py</code> is the FastAPI application. It owns the endpoints, the request order above, the admin API, and the lifespan that wires everything together at startup.
* <code>app/config.py</code> reads every setting from the environment with a safe default. No real secret lives in code.
* <code>app/auth.py</code> owns teams and usage in SQLite. It stores only SHA 256 hashes of API keys, never plaintext, and it seeds the two demo teams on first startup.
* <code>app/budgets.py</code> owns budget math: prompt token estimation, period boundaries, remaining budget, and cost estimates from the price table.
* <code>app/ratelimit.py</code> owns the token bucket. It has two backends behind one interface: a Redis bucket driven by a Lua script, and an in memory bucket with identical semantics.
* <code>app/router.py</code> owns routing and failover. It loads <code>routing.yaml</code> and walks each model chain in order.
* <code>app/providers/</code> owns the four provider clients. Each one implements one async <code>chat</code> method and returns an OpenAI compatible response dict.
* <code>app/metrics.py</code> owns the Prometheus counters and histogram.
* <code>app/tracing.py</code> owns OpenTelemetry. It is a no op when no OTLP endpoint is configured, so tracing can never break startup.
* <code>routing.yaml</code> maps each model to its ordered provider chain.
* <code>grafana/dashboard.json</code> is a dashboard definition aimed at the metrics in this repo.
* <code>docker-compose.yml</code> wires the gateway, Redis, Prometheus, Grafana, and an optional Ollama service together.

## Design decisions

### Why Python and FastAPI, not Go

<p align="justify">
Go was considered and rejected for two reasons. First, Go is not new territory here: the portfolio already has three Go repos, <code>raft-kv-store</code>, <code>mini-kafka</code>, and <code>stonebridge</code>, so a fourth Go service would repeat ground already covered. Second, this sandbox has no Go toolchain, so a Go build could not be compiled or tested here, and an untested build is not a build worth shipping. FastAPI is verifiable here, the LLM provider APIs are Python first, and the async client support in <code>httpx</code> fits the gateway shape exactly: many small outbound calls, each with its own timeout, each mapped to one response. The genuinely new territory in this project is the gateway itself: the Redis token bucket, the per team budgets, the provider failover, and the OpenTelemetry plus Prometheus plus Grafana observability.
</p>

### Why SQLite for budgets

<p align="justify">
Budgets and usage are small, structured, and read and written by one process. SQLite fits that shape with zero moving parts: no server to run, no connection pool to tune, and a file that can be copied, inspected, and backed up with ordinary tools. Teams and usage live in two tables, and every budget question is one query over the current period. If the gateway ever needs several replicas, the budget store is the piece to replace with Postgres, and the code is shaped so that swap is local to <code>app/auth.py</code>. For a gateway that starts as one service, SQLite is the honest choice, and it is the choice that keeps the quickstart to four commands.
</p>

### Why a Lua script for the Redis bucket

<p align="justify">
A token bucket needs a read, a refill calculation, and a write to happen as one atomic step. Done as separate Redis commands, two concurrent requests can both read the same balance and both pass, which overspends the bucket. The Lua script does the read, the refill, the check, and the decrement inside one Redis execution, so the bucket can never overspend no matter how many gateway workers run at once. The script takes the refill rate and the burst capacity as arguments, so each team can carry its own limits while sharing one script. The script was verified against <code>fakeredis</code> in the test suite: with a burst of 2, two calls pass, the third is denied, and after one second of refill at 5 tokens per second the next call passes again.
</p>

### Why the in memory fallback

<p align="justify">
A gateway must not die because its rate limiter backend is down. Redis is a dependency, and dependencies fail. So the gateway tries Redis only when <code>REDIS_URL</code> is set and Redis answers a ping, and otherwise it uses an in memory bucket with the same interface and the same semantics. Startup never fails because Redis is down, and <code>/health</code> reports which backend is live so the operator always knows. The tradeoff is honest and stated in the README: the in memory bucket is per process, so a multi replica deployment would need Redis for consistent limits. One process, one bucket, no surprises.
</p>

### How the fallback chain is ordered

<p align="justify">
Each model chain in <code>routing.yaml</code> is ordered by quality first and cost second. For <code>gpt-4o-mini</code> the chain is OpenAI, then Anthropic, then Ollama: the native provider first, a strong hosted fallback second, and a local model last so a request still has somewhere to go when both hosted providers are down. For <code>claude-haiku</code> the order is Anthropic, then OpenAI, then Ollama, for the same reason. For <code>llama3</code> the chain is Ollama first, because the model is local, with OpenAI as the hosted fallback. The Mock models exist so the whole failover path can be exercised without any real provider: <code>mock-echo</code> routes to one Mock provider, <code>mock-failover</code> routes to a flaky Mock provider then a healthy one, and <code>mock-dead</code> routes to a Mock provider that always fails.
</p>

### Why the response carries a gateway object

<p align="justify">
A proxy that hides which provider served a request makes debugging impossible. Every chat response therefore carries a top level <code>gateway</code> object with three fields: the serving provider, the number of attempts, and the latency in milliseconds. A client can log it, a test can assert on it, and an operator can see failover happening in the response itself without opening a dashboard. The provider response is returned untouched apart from this one added object.
</p>

## How routing and failover work

<p align="justify">
Routing is data, not code. <code>routing.yaml</code> maps each model to an ordered list of providers, and the router walks that list in order. An unknown model is rejected with HTTP 400 before any provider is called, so a typo never becomes a provider bill.
</p>

```yaml
models:
  gpt-4o-mini:
    - openai
    - anthropic
    - ollama
  claude-haiku:
    - anthropic
    - openai
    - ollama
  llama3:
    - ollama
    - openai
  mock-echo:
    - mock
  mock-failover:
    - mock-flaky
    - mock
  mock-dead:
    - mock-dead
```

<p align="justify">
Failover triggers on retryable provider errors only: HTTP 5xx, timeout, connection error, and provider 429. A provider 4xx other than 429 is treated as not retryable, because retrying the same bad request against another provider cannot fix it, and the gateway answers 502 with the provider error instead. Each failed attempt increments <code>gateway_provider_errors_total</code> for that provider, and each move to the next provider increments <code>gateway_failovers_total</code>. A failover is counted only when another provider actually follows in the chain, so a single provider chain that fails does not inflate the failover count. If every provider in the chain fails, the gateway answers HTTP 502 with the last error in the body.
</p>

<p align="justify">
The measured failover path, from the live smoke run: a request to <code>mock-failover</code> answered HTTP 200 with the serving provider <code>mock</code> and 2 attempts, after the first provider in the chain failed once. The latency measured 1.06 ms, which is the Mock provider running in process, not a real provider round trip.
</p>

## Budgets

<p align="justify">
Every team has a token budget for a period, monthly by default, daily if the team was created that way. The period starts on the 1st of the current month in UTC for a monthly budget, and at midnight UTC for a daily budget. Usage is summed from the usage table for the current period only, so a new period starts clean with no manual reset.
</p>

<p align="justify">
Before a request reaches a provider, the gateway estimates its cost in tokens: the prompt estimate plus the requested <code>max_tokens</code>. The prompt estimate is about one token per four characters of message text, which is rough but conservative enough for a gate. If the estimate is larger than the budget that remains, the request is rejected with HTTP 402 and a body that names the numbers, and the rejection is recorded in <code>gateway_budget_rejected_total</code>. The measured case from the smoke run: a team with a 10 token budget received a request needing about 259 tokens, and the gateway answered 402 with the message that the request needs about 259 tokens and 10 remain for this period. The estimate of 259 is the prompt estimate of 3 plus the requested <code>max_tokens</code> of 256.
</p>

<p align="justify">
After a successful call, the real token counts from the provider response are recorded, not the estimate. Each usage row carries the team, the model, the serving provider, the prompt and completion token counts, a cost estimate in USD, and a timestamp. Cost estimates come from a small per model price table in <code>config.py</code>, and they are labelled estimates everywhere they appear, because provider prices change and the gateway does not fetch live pricing. Mock and local models are priced at zero.
</p>

## Rate limiting

<p align="justify">
Rate limiting is a token bucket, and it is separate from budgets on purpose. Budgets count LLM tokens over a month. Rate limiting counts requests over seconds, and it protects the gateway and the providers from a hot client right now. Each request costs one bucket token, and it must pass two buckets: one per team, and one per team plus model. A team that hammers one model hits the model bucket first, while a team that sprays requests across many models hits the team bucket. Both buckets share the team refill rate and burst capacity, which are configurable per team and fall back to the config defaults.
</p>

<p align="justify">
When a bucket is empty, the gateway answers HTTP 429 with a <code>Retry-After</code> header and a body naming the rejection, and the rejection is recorded in <code>gateway_rate_limited_total</code>. The measured case from the smoke run: a team with a refill of 0 and a burst of 2 served 2 requests, then answered 429 on the next 3 requests, with a <code>Retry-After</code> of 60 seconds, because a bucket with no refill never regains tokens. A team with a normal refill regains tokens at its refill rate, so a 429 is a pause, not a ban.
</p>

<p align="justify">
The Redis bucket and the in memory bucket share one interface and one set of semantics, so switching backends changes nothing about the request path. The Redis bucket is atomic through its Lua script. The in memory bucket is guarded by an asyncio lock. Per team refill and burst are stored on the team row, so an operator can raise one team limit without restarting the gateway and without touching any other team.
</p>

## Providers

<p align="justify">
Each provider implements one async <code>chat</code> method that takes messages, a model, a max token count, and a temperature, and returns an OpenAI compatible response dict. A failure raises <code>ProviderError</code>, which carries the provider name, a message, an HTTP status, and a flag saying whether the error is retryable. The router only fails over on retryable errors.
</p>

| Provider | What it does | Status |
|---|---|---|
| `openai` | POST to `{base}/v1/chat/completions` with a Bearer key | Implemented and unit tested with mocked HTTP. Real calls not run here, no key in this sandbox. |
| `anthropic` | POST to `/v1/messages` with `x-api-key` and `anthropic-version`, then maps the response to OpenAI shape | Implemented and unit tested with mocked HTTP. Real calls not run here, no key in this sandbox. |
| `ollama` | POST to `{base}/api/chat` with `stream` off, then maps the response to OpenAI shape | Implemented and unit tested with mocked HTTP. Real calls not run here, no local Ollama in this sandbox. |
| `mock` | In process canned responses, configurable to fail the first N calls or to always fail | Implemented, unit tested, and verified live in the smoke run. |

<p align="justify">
The Anthropic mapping deserves one line: Anthropic takes a separate <code>system</code> field, so the provider lifts system messages out of the message list and passes the rest through as the conversation. The response text blocks are joined into one assistant message, and the Anthropic token counts become the OpenAI usage object. The Ollama mapping is similar: the local chat response becomes an OpenAI compatible completion, using the Ollama evaluation counts when present and a character based estimate when they are not.
</p>

## API reference

<p align="justify">
Auth and validation errors use the FastAPI detail shape, <code>{"detail": "..."}</code>. Gateway rejections use an error object, <code>{"error": {"message": "...", "type": "..."}}</code>. Every example below is taken from the live smoke run against the real server, so the values are measured, not illustrative.
</p>

### `GET /health`

<p align="justify">
Returns the gateway status, the budget store, the rate limiter backend, and each provider as configured or unconfigured. This is not a live probe: a provider marked configured has its key or base URL set, and nothing here calls a provider.
</p>

```bash
curl -s http://127.0.0.1:8000/health
```

```json
{"status":"ok","budget_store":"sqlite","rate_limiter":"memory","providers":{"openai":{"configured":false},"anthropic":{"configured":false},"ollama":{"configured":true},"mock":{"configured":true}}}
```

### `POST /v1/chat/completions`

<p align="justify">
The OpenAI compatible chat endpoint. Authenticate with the <code>X-API-Key</code> header or an <code>Authorization: Bearer</code> token carrying a team key. The request body takes <code>model</code>, <code>messages</code>, <code>max_tokens</code> (default 256), and <code>temperature</code> (default 1.0). The response is the provider response plus a top level <code>gateway</code> object.
</p>

```bash
curl -s -X POST http://127.0.0.1:8000/v1/chat/completions \
  -H "X-API-Key: demo-alpha-key" -H "Content-Type: application/json" \
  -d '{"model":"mock-echo","messages":[{"role":"user","content":"hello gateway"}],"max_tokens":64,"temperature":0}'
```

```json
{"id":"chatcmpl-44ec95ea94aa43229aded55e","object":"chat.completion","created":1796402948,"model":"mock-echo","choices":[{"index":0,"message":{"role":"assistant","content":"Mock reply to your 1 message(s). Last message: hello gateway"},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":15,"total_tokens":18},"gateway":{"provider":"mock","attempts":1,"latency_ms":1.04}}
```

<p align="justify">
The same call against <code>mock-failover</code> answered HTTP 200 with the serving provider <code>mock</code> and 2 attempts, after the first provider in the chain failed once. Latency measured 1.06 ms. Both latencies are Mock provider values measured in process on the sandbox, not real provider round trips.
</p>

```json
{"id":"chatcmpl-1c4f54930c344928b5ade1ce","object":"chat.completion","created":1796402948,"model":"mock-failover","choices":[{"index":0,"message":{"role":"assistant","content":"Mock reply to your 1 message(s). Last message: hello gateway"},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":15,"total_tokens":18},"gateway":{"provider":"mock","attempts":2,"latency_ms":1.06}}
```

<p align="justify">
Error answers, all measured:
</p>

```json
{"detail":"missing API key"}
```

<p align="justify">
HTTP 401 when no key is sent. A wrong key answers 401 with <code>{"detail":"invalid API key"}</code>.
</p>

```json
{"detail":"unknown model: no-such-model"}
```

<p align="justify">
HTTP 400 when the model is not in <code>routing.yaml</code>.
</p>

```json
{"error":{"message":"rate limit exceeded","type":"rate_limit"}}
```

<p align="justify">
HTTP 429 when a token bucket is empty, with a <code>Retry-After</code> header. The smoke run measured a <code>Retry-After</code> of 60 seconds for a team with no refill.
</p>

```json
{"error":{"message":"token budget exceeded: request needs about 259 tokens, 10 remain for this period","type":"budget_exceeded"}}
```

<p align="justify">
HTTP 402 when the request would exceed the remaining token budget.
</p>

```json
{"error":{"message":"all providers failed: all providers failed for model mock-dead: Mock provider mock-dead failed on call 1","type":"provider_error"}}
```

<p align="justify">
HTTP 502 when every provider in the chain has failed.
</p>

### `GET /metrics`

<p align="justify">
Prometheus exposition format. See the metrics catalog below for every metric and its meaning.
</p>

### `GET /admin/teams`

<p align="justify">
Lists every team with its budget, its usage in the current period, and its remaining tokens. Requires the admin key. Key hashes are never returned.
</p>

```json
{
  "id": 1,
  "name": "Demo Alpha",
  "budget_tokens": 100000,
  "budget_period": "monthly",
  "rate_refill": null,
  "rate_burst": null,
  "created_at": "2026-12-04T16:48:16.208791+00:00",
  "usage_this_period": {
    "prompt_tokens": 6,
    "completion_tokens": 30,
    "total_tokens": 36,
    "cost_usd_estimate": 0.0,
    "period_start": "2026-12-01T00:00:00+00:00"
  },
  "remaining_tokens": 99964
}
```

<p align="justify">
The team above had made 2 calls totalling 36 tokens, so 99964 of its 100000 token monthly budget remained.
</p>

### `POST /admin/teams`

<p align="justify">
Creates a team and returns its API key once. The key is shown only here, so copy it at creation time. It is never returned again and never stored in plaintext. The example below is the exact measured response, with the key shortened for print.
</p>

```bash
curl -s -X POST http://127.0.0.1:8000/admin/teams \
  -H "X-Admin-Key: smoke-admin-key" -H "Content-Type: application/json" \
  -d '{"name":"Acme Corp","budget_tokens":250000,"budget_period":"monthly","rate_refill":2.0,"rate_burst":4}'
```

```json
{"id":3,"name":"Acme Corp","budget_tokens":250000,"budget_period":"monthly","rate_refill":2.0,"rate_burst":4,"created_at":"2026-12-04T16:50:13.708852+00:00","api_key":"NAdl3jC0-6Wb-v0gMrkxpQzxt-ofmHoDPt-VyhG6ugg"}
```

### `GET /admin/usage`

<p align="justify">
Per team usage. With no query string it returns one summary per team. With <code>?team_id=</code> it returns that team totals plus every usage row. Cost figures are estimates from the price table.
</p>

```json
{
    "team_id": 1,
    "totals": {
        "prompt_tokens": 3,
        "completion_tokens": 15,
        "total_tokens": 18,
        "cost_usd_estimate": 0.0,
        "calls": 1
    },
    "rows": [
        {
            "id": 1,
            "team_id": 1,
            "model": "mock-echo",
            "provider": "mock",
            "prompt_tokens": 3,
            "completion_tokens": 15,
            "cost_usd": 0.0,
            "timestamp": "2026-12-04T16:50:13.759962+00:00"
        }
    ]
}
```

### `GET /admin/providers`

<p align="justify">
Lists each provider as configured or unconfigured, plus the fallback chain for every model from <code>routing.yaml</code>. Requires the admin key.
</p>

```json
{"providers":{"openai":false,"anthropic":false,"ollama":true,"mock":true},"fallback_chains":{"gpt-4o-mini":["openai","anthropic","ollama"],"claude-haiku":["anthropic","openai","ollama"],"llama3":["ollama","openai"],"mock-echo":["mock"],"mock-failover":["mock-flaky","mock"],"mock-dead":["mock-dead"]}}
```

## Observability

### Metrics catalog

<p align="justify">
Every metric the gateway exposes, with its labels and its meaning. All of them were observed live in the smoke run.
</p>

| Metric | Type | Labels | Meaning |
|---|---|---|---|
| `gateway_requests_total` | Counter | `team`, `model`, `provider`, `status` | Chat requests by team, model, serving provider, and HTTP status. Provider is `none` for rejections that never reached a provider. |
| `gateway_request_duration_seconds` | Histogram | `team`, `model` | Request duration in seconds, observed for every chat outcome including rejections. |
| `gateway_failovers_total` | Counter | `provider`, `model` | Moves to the next provider in a chain. Counted only when another provider actually follows. |
| `gateway_rate_limited_total` | Counter | `team` | Requests rejected by the token bucket. |
| `gateway_budget_rejected_total` | Counter | `team` | Requests rejected because the token budget was exhausted. |
| `gateway_provider_errors_total` | Counter | `provider` | Provider errors by provider, including the final failure in a chain. |

<p align="justify">
The measured values after the smoke run: <code>gateway_failovers_total</code> read 1.0 for the <code>mock-flaky</code> provider on <code>mock-failover</code>; <code>gateway_rate_limited_total</code> read 4.0 for the rate limit team; <code>gateway_budget_rejected_total</code> read 1.0 for the tiny budget team; <code>gateway_provider_errors_total</code> read 1.0 each for <code>mock-flaky</code> and <code>mock-dead</code>. The rate limit counter reads 4 rather than 3 because the smoke script made one extra probe to read the <code>Retry-After</code> header, and that probe was also rate limited.
</p>

### OpenTelemetry

<p align="justify">
Every chat request creates a <code>gateway.chat</code> span carrying the team and the model, and each provider attempt creates a child span carrying the model. The OTLP exporter is used only when <code>OTEL_EXPORTER_OTLP_ENDPOINT</code> is set. Without an endpoint, tracing is a no op and startup never fails. The OTLP exporter path was not verified against a real collector here, because no collector was available in this sandbox.
</p>

### Grafana

<p align="justify">
<code>grafana/dashboard.json</code> defines a dashboard titled LLM Gateway with six panels: request rate by status, latency p50 and p95 from the duration histogram, failover count, rate limit and budget rejections, per provider errors, and requests by provider. It is aimed at the metrics above and expects a Prometheus data source. It is provided only. No Grafana instance was available here, so the dashboard was validated as JSON and never rendered.
</p>

## Configuration

<p align="justify">
Every setting comes from the environment. The table lists every variable, its default, and what it does. <code>.env.example</code> carries the same list with placeholder values and no real secrets.
</p>

| Variable | Default | Meaning |
|---|---|---|
| `REDIS_URL` | unset | Redis URL for the token bucket. Leave unset to use the in memory bucket. |
| `OPENAI_API_KEY` | unset | OpenAI key. Leave unset and the OpenAI provider reports unconfigured. |
| `ANTHROPIC_API_KEY` | unset | Anthropic key. Leave unset and the Anthropic provider reports unconfigured. |
| `OLLAMA_BASE_URL` | `http://localhost:11434` | Base URL for the Ollama provider. |
| `ADMIN_API_KEY` | `dev-admin-key-change-me` | Admin key for the admin endpoints. Dev only default, change it in any real deployment. |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | unset | OTLP endpoint for tracing. Leave unset and tracing is a no op. |
| `DATABASE_URL` | `gateway.db` in the repo root | SQLite database path for teams and usage. |
| `ROUTING_PATH` | `routing.yaml` in the repo root | Routing table path. |
| `RATE_REFILL_PER_SEC` | `5` | Default token bucket refill per second. |
| `RATE_BURST` | `10` | Default token bucket burst capacity. |
| `DEFAULT_BUDGET_TOKENS` | `100000` | Default token budget for new teams. |
| `DEFAULT_BUDGET_PERIOD` | `monthly` | Default budget period for new teams. |
| `MOCK_FAIL_COUNT` | `0` | Calls the Mock provider fails before serving. |
| `MOCK_FLAKY_FAIL_COUNT` | `1` | Calls the flaky Mock provider fails before serving. |
| `MOCK_DEAD_ALWAYS_FAIL` | `0` | Set to `1` and the dead Mock provider always fails. |

## Demo walkthrough

<p align="justify">
The walkthrough below is the exact smoke run against the real server, with the measured outputs. The server ran with <code>MOCK_FAIL_COUNT=0</code>, <code>MOCK_FLAKY_FAIL_COUNT=1</code>, <code>MOCK_DEAD_ALWAYS_FAIL=1</code>, and a throwaway database, so the Mock provider fails once on the failover chain and always fails on the dead chain.
</p>

```bash
ADMIN_API_KEY=smoke-admin-key MOCK_FAIL_COUNT=0 MOCK_FLAKY_FAIL_COUNT=1 \
  MOCK_DEAD_ALWAYS_FAIL=1 DATABASE_URL=/tmp/smoke-gateway.db \
  .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8123
```

<p align="justify">
Health first. The gateway reports the in memory limiter, because no <code>REDIS_URL</code> was set, and OpenAI and Anthropic as unconfigured, because no keys were set.
</p>

```bash
curl -s http://127.0.0.1:8123/health
```

```json
{"status":"ok","budget_store":"sqlite","rate_limiter":"memory","providers":{"openai":{"configured":false},"anthropic":{"configured":false},"ollama":{"configured":true},"mock":{"configured":true}}}
```

<p align="justify">
A chat through the Mock provider, using the seeded Demo Alpha key. One attempt, served by <code>mock</code>, latency 1.04 ms, usage 3 prompt tokens and 15 completion tokens.
</p>

```bash
curl -s -X POST http://127.0.0.1:8123/v1/chat/completions \
  -H "X-API-Key: demo-alpha-key" -H "Content-Type: application/json" \
  -d '{"model":"mock-echo","messages":[{"role":"user","content":"hello gateway"}],"max_tokens":64,"temperature":0}'
```

```json
{"id":"chatcmpl-44ec95ea94aa43229aded55e","object":"chat.completion","created":1796402948,"model":"mock-echo","choices":[{"index":0,"message":{"role":"assistant","content":"Mock reply to your 1 message(s). Last message: hello gateway"},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":15,"total_tokens":18},"gateway":{"provider":"mock","attempts":1,"latency_ms":1.04}}
```

<p align="justify">
A forced failover. The first provider in the <code>mock-failover</code> chain fails once, the second serves, and the gateway object says so: 2 attempts, serving provider <code>mock</code>, latency 1.06 ms.
</p>

```bash
curl -s -X POST http://127.0.0.1:8123/v1/chat/completions \
  -H "X-API-Key: demo-alpha-key" -H "Content-Type: application/json" \
  -d '{"model":"mock-failover","messages":[{"role":"user","content":"hello gateway"}],"max_tokens":64,"temperature":0}'
```

```json
{"id":"chatcmpl-1c4f54930c344928b5ade1ce","object":"chat.completion","created":1796402948,"model":"mock-failover","choices":[{"index":0,"message":{"role":"assistant","content":"Mock reply to your 1 message(s). Last message: hello gateway"},"finish_reason":"stop"}],"usage":{"prompt_tokens":3,"completion_tokens":15,"total_tokens":18},"gateway":{"provider":"mock","attempts":2,"latency_ms":1.06}}
```

<p align="justify">
Every provider fails. The dead chain has one provider and it always fails, so the gateway answers 502.
</p>

```bash
curl -s -X POST http://127.0.0.1:8123/v1/chat/completions \
  -H "X-API-Key: demo-alpha-key" -H "Content-Type: application/json" \
  -d '{"model":"mock-dead","messages":[{"role":"user","content":"hello gateway"}],"max_tokens":64,"temperature":0}'
```

```json
{"error":{"message":"all providers failed: all providers failed for model mock-dead: Mock provider mock-dead failed on call 1","type":"provider_error"}}
```

<p align="justify">
Rate limiting, live. A team created with a refill of 0 and a burst of 2 served 2 requests, then answered 429 on the next 3, with a <code>Retry-After</code> of 60 seconds.
</p>

```bash
curl -s -X POST http://127.0.0.1:8123/admin/teams \
  -H "X-Admin-Key: smoke-admin-key" -H "Content-Type: application/json" \
  -d '{"name":"Smoke RL","budget_tokens":100000,"rate_refill":0,"rate_burst":2}'
for i in 1 2 3 4 5; do
  curl -s -o /dev/null -w "request $i: HTTP %{http_code}\n" -X POST http://127.0.0.1:8123/v1/chat/completions \
    -H "X-API-Key: <team key>" -H "Content-Type: application/json" \
    -d '{"model":"mock-echo","messages":[{"role":"user","content":"hi"}],"max_tokens":64}'
done
```

```text
request 1: HTTP 200
request 2: HTTP 200
request 3: HTTP 429
request 4: HTTP 429
request 5: HTTP 429
```

<p align="justify">
Budget enforcement, live. A team created with a 10 token budget received a request needing about 259 tokens and was answered 402.
</p>

```bash
curl -s -X POST http://127.0.0.1:8123/admin/teams \
  -H "X-Admin-Key: smoke-admin-key" -H "Content-Type: application/json" \
  -d '{"name":"Smoke Budget","budget_tokens":10}'
curl -s -X POST http://127.0.0.1:8123/v1/chat/completions \
  -H "X-API-Key: <team key>" -H "Content-Type: application/json" \
  -d '{"model":"mock-echo","messages":[{"role":"user","content":"hello gateway"}],"max_tokens":256}'
```

```json
{"error":{"message":"token budget exceeded: request needs about 259 tokens, 10 remain for this period","type":"budget_exceeded"}}
```

<p align="justify">
Usage after the run, from <code>/admin/usage</code>. Demo Alpha made 2 calls totalling 36 tokens. The rate limit team made 2 calls totalling 26 tokens. The tiny budget team made 0 calls, because its only request was rejected before any provider was called.
</p>

```json
{"team_id": 1, "team_name": "Demo Alpha", "prompt_tokens": 6, "completion_tokens": 30, "total_tokens": 36, "cost_usd_estimate": 0.0, "calls": 2}
{"team_id": 3, "team_name": "Smoke RL", "prompt_tokens": 2, "completion_tokens": 24, "total_tokens": 26, "cost_usd_estimate": 0.0, "calls": 2}
{"team_id": 4, "team_name": "Smoke Budget", "prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0, "cost_usd_estimate": 0.0, "calls": 0}
```

<p align="justify">
Metrics after the run, from <code>/metrics</code>. The rate limit counter reads 4.0 rather than 3.0 because the smoke script made one extra probe to read the <code>Retry-After</code> header, and that probe was also rate limited.
</p>

```text
gateway_requests_total{model="mock-echo",provider="mock",status="200",team="Demo Alpha"} 1.0
gateway_requests_total{model="mock-failover",provider="mock",status="200",team="Demo Alpha"} 1.0
gateway_requests_total{model="mock-dead",provider="mock-dead",status="502",team="Demo Alpha"} 1.0
gateway_requests_total{model="mock-echo",provider="none",status="401",team="unknown"} 1.0
gateway_requests_total{model="no-such-model",provider="none",status="400",team="Demo Alpha"} 1.0
gateway_requests_total{model="mock-echo",provider="mock",status="200",team="Smoke RL"} 2.0
gateway_requests_total{model="mock-echo",provider="none",status="429",team="Smoke RL"} 4.0
gateway_requests_total{model="mock-echo",provider="none",status="402",team="Smoke Budget"} 1.0
gateway_failovers_total{model="mock-failover",provider="mock-flaky"} 1.0
gateway_rate_limited_total{team="Smoke RL"} 4.0
gateway_budget_rejected_total{team="Smoke Budget"} 1.0
gateway_provider_errors_total{provider="mock-flaky"} 1.0
gateway_provider_errors_total{provider="mock-dead"} 1.0
```

## Tests

<p align="justify">
39 tests pass, with zero failures. Run them with:
</p>

```bash
.venv/bin/python -m pytest -q
```

<p align="justify">
What the suite covers:
</p>

* Token bucket: refill over time, burst capacity, deny when empty, retry after value, per team isolation, per key refill and burst, and the Redis bucket against <code>fakeredis</code> with its Lua script.
* Limiter fallback: the factory returns the in memory bucket when no Redis URL is set, and when Redis is down.
* Auth: missing key answers 401, bad key answers 401, good key passes, Bearer auth passes.
* Budgets: a call inside budget succeeds and is recorded in usage, a call over budget answers 402, and the rejection appears in metrics.
* Rate limiting over HTTP: a team with a burst of 2 serves 2 requests then answers 429 with a <code>Retry-After</code> header, and two teams are limited independently.
* Router: primary fails and fallback serves with 2 attempts, all providers fail and the router raises, unknown model raises, and the Mock provider fails its configured number of times then serves.
* Provider clients with mocked HTTP: OpenAI success and error mapping for 500, 429, and 400; Anthropic message mapping including the system field and the usage mapping; Ollama mapping and connection error handling.
* API surface: health shape, every metric name present in <code>/metrics</code>, failover recorded in metrics, admin auth required, team creation and listing without key hashes, usage summaries, and provider chains.
* The Lua script for the Redis bucket is exercised through <code>fakeredis</code> with the <code>lupa</code> package, so the script logic itself is tested, not only the Python around it.

## Failure modes

<p align="justify">
What happens when each piece breaks, and what the client sees.
</p>

* <code>Provider returns HTTP 5xx.</code> The error is retryable, so the router moves to the next provider in the chain. The failed attempt increments <code>gateway_provider_errors_total</code> for that provider, and the move increments <code>gateway_failovers_total</code>. The client sees a normal response from the fallback provider, with the attempt count in the <code>gateway</code> object.
* <code>Provider returns 429.</code> The error is retryable, so the router fails over the same way. The gateway does not itself wait and retry the same provider.
* <code>Timeout or connection error.</code> The error is retryable, so the router fails over the same way. The provider clients use a 30 second timeout for hosted providers and 60 seconds for Ollama.
* <code>Provider returns 4xx other than 429.</code> The error is not retryable, so the gateway answers 502 with the provider error and does not fail over. Retrying a bad request against another provider cannot fix it.
* <code>Every provider fails.</code> The gateway answers HTTP 502 with the last error in the body. Measured in the smoke run against <code>mock-dead</code>.
* <code>Redis is down or unset.</code> The gateway starts with the in memory bucket and reports <code>memory</code> in <code>/health</code>. Requests keep flowing. The tradeoff is that limits are per process until Redis returns.
* <code>Budget is exhausted.</code> The gateway answers HTTP 402 before any provider is called, so a rejected request costs nothing. The rejection is recorded in <code>gateway_budget_rejected_total</code>. Measured in the smoke run.
* <code>Bucket is empty.</code> The gateway answers HTTP 429 with a <code>Retry-After</code> header. The rejection is recorded in <code>gateway_rate_limited_total</code>. Measured in the smoke run.
* <code>Unknown model.</code> The gateway answers HTTP 400 before auth dependent work, and no provider is called.
* <code>Missing or bad team key.</code> The gateway answers HTTP 401 and the request never reaches a provider.
* <code>Wrong admin key.</code> The admin endpoints answer HTTP 401. Team keys and admin keys are checked independently, so a team key never opens the admin API.

## Project structure

```text
llm-gateway/
  app/
    main.py            FastAPI app, endpoints, request order, lifespan
    config.py          Settings from the environment, price table
    auth.py            SQLite teams and usage, key hashing, demo seeds
    budgets.py         Budget math, period boundaries, cost estimates
    ratelimit.py       Token bucket: Redis Lua script and in memory fallback
    router.py          Routing table loading, failover walk
    metrics.py         Prometheus counters and histogram
    tracing.py         OpenTelemetry setup, no op without an endpoint
    providers/
      __init__.py
      base.py          ProviderError, response helpers
      openai.py        OpenAI client
      anthropic.py     Anthropic client with OpenAI mapping
      ollama.py        Ollama client with OpenAI mapping
      mock.py          Mock provider for tests and the demo
  tests/
    conftest.py
    test_ratelimit.py
    test_budgets_auth.py
    test_router_providers.py
    test_api.py
  grafana/
    dashboard.json     Grafana dashboard definition
  prometheus/
    prometheus.yml     Scrape config for the Compose stack
  routing.yaml         Model to provider chain map
  docker-compose.yml   Gateway, Redis, Prometheus, Grafana, Ollama
  requirements.txt     Pinned versions actually installed and tested
  .env.example         Every variable with placeholder values
  README.md
  LICENSE              MIT
  .gitignore
```

## What is verified and what is not

<p align="justify">
Redis, Grafana, <code>docker-compose</code>, and real OpenAI, Anthropic, and Ollama calls are provided but NOT verified here: no Redis server, no Grafana, no Docker daemon, and no API keys were available in this sandbox. The in memory token bucket, the Mock provider failover, the budgets, <code>/metrics</code>, and the live server smoke tests ARE verified, with the measured numbers in the demo walkthrough above.
</p>

| Piece | Status |
|---|---|
| 39 pytest tests | Verified: 39 pass, 0 fail |
| In memory token bucket | Verified live: refill, burst, deny, per team isolation, per key limits |
| Redis token bucket Lua script | Verified against fakeredis: burst 2 allows 2, denies the third, refills after 1 second at 5 per second |
| Redis backend against a real server | Provided, not verified: no Redis server in this sandbox |
| Mock provider failover | Verified live: 2 attempts, serving provider mock, latency 1.06 ms |
| Budgets and 402 | Verified live: 10 token budget, request needing about 259 tokens, HTTP 402 |
| Rate limiting and 429 | Verified live: burst 2 serves 2, then 429 with <code>Retry-After</code> 60 |
| Auth and admin endpoints | Verified live: 401s, Bearer auth, team creation, usage, provider chains |
| Prometheus metrics | Verified live: every metric name present with the measured values above |
| OpenTelemetry spans | Code runs and tracing is a no op without an endpoint. OTLP export not verified against a real collector. |
| Grafana dashboard | Provided only: validated as JSON, never rendered, no Grafana here |
| Docker Compose stack | Provided only: never run, no Docker daemon here |
| OpenAI, Anthropic, Ollama clients | Implemented and unit tested with mocked HTTP. Real calls not run, no keys and no local Ollama here. |
| Multi process and multi replica behaviour | Not verified: the in memory bucket is per process by design |

## Limitations

<p align="justify">
Honest limits, stated plainly:
</p>

* Responses are complete, not streamed. The gateway does not yet pass server sent events through from providers.
* The budget estimate is rough, about one token per four characters, so a request near the budget edge can be admitted on estimate and recorded on real counts.
* The in memory bucket is per process. Two gateway replicas do not share limits without Redis.
* The SQLite store is single file and single writer friendly. It is the right store for one gateway and the wrong store for a fleet.
* The admin API has no audit log. Team creation and budget changes are not recorded as events.
* There is no TLS termination in the gateway. Put a reverse proxy in front of it in any real deployment.
* The demo keys are public by design. Rotate them out and set a real <code>ADMIN_API_KEY</code> before any real use.
* Cost estimates come from a static price table and are labelled estimates. Provider prices change and the gateway does not fetch live pricing.

## Roadmap

<p align="justify">
What comes next, in rough order:
</p>

* Streaming responses passed through as server sent events, with token counts recorded when the stream closes.
* Retry with backoff on a single provider before failing over, for transient 5xx errors.
* A circuit breaker per provider, so a provider that fails repeatedly is skipped for a cooldown window.
* A Postgres budget store behind the same interface, for multi replica deployments.
* Cost alerts when a team passes 80 percent of its budget in a period.
* An audit log for admin actions.
* A Helm chart next to the Compose stack.
* Load tests with measured throughput and latency on real hardware, reported as measured numbers only.
* An end to end Ollama run against a local model, so the local chain is verified live as well as mocked.

## License

<p align="justify">
MIT. See <code>LICENSE</code>.
</p>
