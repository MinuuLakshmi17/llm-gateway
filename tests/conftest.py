"""Shared fixtures for the gateway tests."""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app

ADMIN_KEY = "test-admin-key"


@pytest.fixture
def settings(tmp_path):
    return Settings(
        database_path=str(tmp_path / "test.db"),
        admin_api_key=ADMIN_KEY,
        rate_refill_per_sec=5.0,
        rate_burst=10,
    )


@pytest.fixture
def client(settings):
    app = create_app(settings=settings, seed_demo=False)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def team_key(client):
    response = client.post(
        "/admin/teams",
        json={"name": "Test Team", "budget_tokens": 100000, "budget_period": "monthly"},
        headers={"X-Admin-Key": ADMIN_KEY},
    )
    assert response.status_code == 200
    return response.json()["api_key"]


def chat(client, key, model="mock-echo", max_tokens=64, messages=None):
    return client.post(
        "/v1/chat/completions",
        json={
            "model": model,
            "messages": messages or [{"role": "user", "content": "hello gateway"}],
            "max_tokens": max_tokens,
            "temperature": 0.0,
        },
        headers={"X-API-Key": key} if key else {},
    )
