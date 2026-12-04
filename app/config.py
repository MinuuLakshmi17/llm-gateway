"""Configuration for llm-gateway.

Every setting comes from an environment variable with a safe default.
No real secret is ever stored here. See .env.example for the full list.
"""

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent

# Price table in USD per 1M tokens: (input price, output price).
# These are estimates used only for the cost_usd column in usage records.
# Mock and local models cost nothing.
PRICE_TABLE = {
    "gpt-4o-mini": (0.15, 0.60),
    "claude-haiku": (0.80, 4.00),
    "llama3": (0.0, 0.0),
    "mock-echo": (0.0, 0.0),
    "mock-failover": (0.0, 0.0),
    "mock-dead": (0.0, 0.0),
}


@dataclass
class Settings:
    redis_url: str | None = None
    ollama_base_url: str = "http://localhost:11434"
    openai_api_key: str | None = None
    anthropic_api_key: str | None = None
    admin_api_key: str = "dev-admin-key-change-me"
    otel_endpoint: str | None = None
    database_path: str = str(REPO_ROOT / "gateway.db")
    routing_path: str = str(REPO_ROOT / "routing.yaml")
    default_budget_tokens: int = 100000
    default_budget_period: str = "monthly"
    rate_refill_per_sec: float = 5.0
    rate_burst: int = 10
    mock_fail_count: int = 0
    mock_flaky_fail_count: int = 1
    mock_dead_always_fail: bool = False
    price_table: dict = field(default_factory=lambda: dict(PRICE_TABLE))


def load_settings() -> Settings:
    """Read settings from the environment."""
    return Settings(
        redis_url=os.environ.get("REDIS_URL") or None,
        ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
        openai_api_key=os.environ.get("OPENAI_API_KEY") or None,
        anthropic_api_key=os.environ.get("ANTHROPIC_API_KEY") or None,
        admin_api_key=os.environ.get("ADMIN_API_KEY", "dev-admin-key-change-me"),
        otel_endpoint=os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT") or None,
        database_path=os.environ.get("DATABASE_URL") or str(REPO_ROOT / "gateway.db"),
        routing_path=os.environ.get("ROUTING_PATH") or str(REPO_ROOT / "routing.yaml"),
        default_budget_tokens=int(os.environ.get("DEFAULT_BUDGET_TOKENS", "100000")),
        default_budget_period=os.environ.get("DEFAULT_BUDGET_PERIOD", "monthly"),
        rate_refill_per_sec=float(os.environ.get("RATE_REFILL_PER_SEC", "5")),
        rate_burst=int(os.environ.get("RATE_BURST", "10")),
        mock_fail_count=int(os.environ.get("MOCK_FAIL_COUNT", "0")),
        mock_flaky_fail_count=int(os.environ.get("MOCK_FLAKY_FAIL_COUNT", "1")),
        mock_dead_always_fail=os.environ.get("MOCK_DEAD_ALWAYS_FAIL", "0") == "1",
    )
