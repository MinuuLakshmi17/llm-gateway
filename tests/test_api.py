"""API surface tests: health, metrics, admin endpoints."""

from tests.conftest import ADMIN_KEY, chat


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["budget_store"] == "sqlite"
    assert body["rate_limiter"] == "memory"
    assert body["providers"]["mock"]["configured"] is True
    assert body["providers"]["openai"]["configured"] is False
    assert body["providers"]["anthropic"]["configured"] is False
    assert body["providers"]["ollama"]["configured"] is True


def test_metrics_contains_metric_names(client):
    response = client.get("/metrics")
    assert response.status_code == 200
    text = response.text
    for name in (
        "gateway_requests_total",
        "gateway_request_duration_seconds",
        "gateway_failovers_total",
        "gateway_rate_limited_total",
        "gateway_budget_rejected_total",
        "gateway_provider_errors_total",
    ):
        assert name in text, f"missing metric {name}"


def test_metrics_records_failover(client, team_key):
    chat(client, team_key, model="mock-failover")
    text = client.get("/metrics").text
    assert "gateway_failovers_total" in text
    assert "gateway_provider_errors_total" in text


def test_admin_requires_key(client):
    assert client.get("/admin/teams").status_code == 401
    assert client.get("/admin/teams", headers={"X-Admin-Key": "wrong"}).status_code == 401
    assert client.get("/admin/usage").status_code == 401
    assert client.get("/admin/providers").status_code == 401


def test_admin_create_and_list_teams(client):
    created = client.post(
        "/admin/teams",
        json={"name": "Acme", "budget_tokens": 12345, "budget_period": "monthly",
              "rate_refill": 2.0, "rate_burst": 4},
        headers={"X-Admin-Key": ADMIN_KEY},
    )
    assert created.status_code == 200
    body = created.json()
    assert body["name"] == "Acme"
    assert body["budget_tokens"] == 12345
    assert body["api_key"]
    assert "api_key_hash" not in body
    listed = client.get("/admin/teams", headers={"X-Admin-Key": ADMIN_KEY}).json()
    assert len(listed["teams"]) == 1
    assert listed["teams"][0]["name"] == "Acme"
    assert listed["teams"][0]["remaining_tokens"] == 12345
    assert "api_key_hash" not in listed["teams"][0]


def test_admin_usage_summary(client, team_key):
    chat(client, team_key)
    report = client.get("/admin/usage", headers={"X-Admin-Key": ADMIN_KEY}).json()
    assert len(report["teams"]) == 1
    summary = report["teams"][0]
    assert summary["calls"] == 1
    assert summary["total_tokens"] > 0
    assert summary["team_name"] == "Test Team"


def test_admin_providers(client):
    response = client.get("/admin/providers", headers={"X-Admin-Key": ADMIN_KEY})
    assert response.status_code == 200
    body = response.json()
    assert body["providers"]["mock"] is True
    assert body["fallback_chains"]["mock-echo"] == ["mock"]
    assert body["fallback_chains"]["gpt-4o-mini"] == ["openai", "anthropic", "ollama"]
