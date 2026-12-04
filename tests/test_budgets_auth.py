"""Auth and budget tests: 401s, budget allow, 402, usage recording, 429."""

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from tests.conftest import ADMIN_KEY, chat


def test_missing_key_401(client):
    response = chat(client, key=None)
    assert response.status_code == 401
    assert "missing API key" in response.json()["detail"]


def test_bad_key_401(client):
    response = chat(client, key="not-a-real-key")
    assert response.status_code == 401
    assert "invalid API key" in response.json()["detail"]


def test_good_key_passes_and_gateway_object(client, team_key):
    response = chat(client, team_key)
    assert response.status_code == 200
    body = response.json()
    assert body["gateway"]["provider"] == "mock"
    assert body["gateway"]["attempts"] == 1
    assert body["choices"][0]["message"]["role"] == "assistant"


def test_bearer_auth_passes(client, team_key):
    response = client.post(
        "/v1/chat/completions",
        json={"model": "mock-echo",
              "messages": [{"role": "user", "content": "hi"}],
              "max_tokens": 64, "temperature": 0.0},
        headers={"Authorization": f"Bearer {team_key}"},
    )
    assert response.status_code == 200


def test_unknown_model_400(client, team_key):
    response = chat(client, team_key, model="no-such-model")
    assert response.status_code == 400


def test_budget_allow_and_usage_recorded(client, team_key):
    response = chat(client, team_key)
    assert response.status_code == 200
    usage = response.json()["usage"]
    assert usage["prompt_tokens"] > 0
    assert usage["completion_tokens"] > 0
    teams = client.get("/admin/teams", headers={"X-Admin-Key": ADMIN_KEY}).json()["teams"]
    team_id = teams[0]["id"]
    report = client.get(f"/admin/usage?team_id={team_id}",
                        headers={"X-Admin-Key": ADMIN_KEY}).json()
    assert report["totals"]["calls"] == 1
    assert report["totals"]["total_tokens"] == (
        usage["prompt_tokens"] + usage["completion_tokens"])
    assert report["rows"][0]["provider"] == "mock"
    assert "cost_usd_estimate" in report["totals"]


def test_budget_exceed_402(client):
    created = client.post(
        "/admin/teams",
        json={"name": "Tiny Budget", "budget_tokens": 10, "budget_period": "monthly"},
        headers={"X-Admin-Key": ADMIN_KEY},
    ).json()
    response = chat(client, created["api_key"], max_tokens=256)
    assert response.status_code == 402
    assert response.json()["error"]["type"] == "budget_exceeded"
    metrics = client.get("/metrics").text
    assert "gateway_budget_rejected_total" in metrics


def test_rate_limited_429(tmp_path):
    settings = Settings(
        database_path=str(tmp_path / "test.db"),
        admin_api_key=ADMIN_KEY,
        rate_refill_per_sec=0.0,
        rate_burst=2,
    )
    app = create_app(settings=settings, seed_demo=False)
    with TestClient(app) as client:
        key = client.post(
            "/admin/teams",
            json={"name": "Tiny Bucket", "budget_tokens": 100000},
            headers={"X-Admin-Key": ADMIN_KEY},
        ).json()["api_key"]
        assert chat(client, key).status_code == 200
        assert chat(client, key).status_code == 200
        limited = chat(client, key)
        assert limited.status_code == 429
        assert "Retry-After" in limited.headers
        assert limited.json()["error"]["type"] == "rate_limit"
        metrics = client.get("/metrics").text
        assert "gateway_rate_limited_total" in metrics


def test_per_team_rate_limit_isolation(tmp_path):
    settings = Settings(
        database_path=str(tmp_path / "test.db"),
        admin_api_key=ADMIN_KEY,
        rate_refill_per_sec=0.0,
        rate_burst=1,
    )
    app = create_app(settings=settings, seed_demo=False)
    with TestClient(app) as client:
        key_a = client.post(
            "/admin/teams", json={"name": "Team A", "budget_tokens": 100000},
            headers={"X-Admin-Key": ADMIN_KEY}).json()["api_key"]
        key_b = client.post(
            "/admin/teams", json={"name": "Team B", "budget_tokens": 100000},
            headers={"X-Admin-Key": ADMIN_KEY}).json()["api_key"]
        assert chat(client, key_a).status_code == 200
        assert chat(client, key_a).status_code == 429
        assert chat(client, key_b).status_code == 200
