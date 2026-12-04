"""Prometheus metrics for the gateway."""

from prometheus_client import CONTENT_TYPE_LATEST, REGISTRY, Counter, Histogram, generate_latest
from starlette.responses import Response

REQUESTS = Counter(
    "gateway_requests_total",
    "Chat completion requests by team, model, provider and status",
    ["team", "model", "provider", "status"],
)
DURATION = Histogram(
    "gateway_request_duration_seconds",
    "Chat completion request duration in seconds",
    ["team", "model"],
)
FAILOVERS = Counter(
    "gateway_failovers_total",
    "Failovers to the next provider in the chain",
    ["provider", "model"],
)
RATE_LIMITED = Counter(
    "gateway_rate_limited_total",
    "Requests rejected by the token bucket rate limiter",
    ["team"],
)
BUDGET_REJECTED = Counter(
    "gateway_budget_rejected_total",
    "Requests rejected because the team token budget was exhausted",
    ["team"],
)
PROVIDER_ERRORS = Counter(
    "gateway_provider_errors_total",
    "Provider errors by provider",
    ["provider"],
)


def metrics_response() -> Response:
    return Response(generate_latest(REGISTRY), media_type=CONTENT_TYPE_LATEST)
