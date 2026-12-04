"""Router failover and provider client tests with mocked HTTP."""

import json

import httpx
import pytest

from app.config import Settings
from app.main import create_app
from app.providers import AnthropicProvider, MockProvider, OllamaProvider, OpenAIProvider
from app.providers.base import ProviderError
from app.router import Router
from tests.conftest import ADMIN_KEY, chat


async def test_router_failover_primary_fails_fallback_serves():
    failovers = []
    errors = []
    providers = {
        "a": MockProvider(fail_count=1, instance_name="a"),
        "b": MockProvider(instance_name="b"),
    }
    router = Router(providers, {"m": ["a", "b"]},
                    on_failover=lambda p, m: failovers.append((p, m)),
                    on_provider_error=lambda p: errors.append(p))
    response, serving, attempts = await router.route(
        "m", [{"role": "user", "content": "hi"}], 64, 0.0)
    assert serving == "b"
    assert attempts == 2
    assert response["choices"][0]["message"]["role"] == "assistant"
    assert failovers == [("a", "m")]
    assert errors == ["a"]


async def test_router_all_fail_raises():
    providers = {
        "a": MockProvider(always_fail=True, instance_name="a"),
        "b": MockProvider(always_fail=True, instance_name="b"),
    }
    router = Router(providers, {"m": ["a", "b"]})
    with pytest.raises(ProviderError):
        await router.route("m", [{"role": "user", "content": "hi"}], 64, 0.0)


async def test_router_unknown_model():
    router = Router({}, {"m": ["a"]})
    with pytest.raises(ValueError):
        await router.route("nope", [], 64, 0.0)


async def test_mock_provider_fail_count_then_serves():
    mock = MockProvider(fail_count=2)
    with pytest.raises(ProviderError):
        await mock.chat([{"role": "user", "content": "hi"}], "mock-echo", 64, 0.0)
    with pytest.raises(ProviderError):
        await mock.chat([{"role": "user", "content": "hi"}], "mock-echo", 64, 0.0)
    response = await mock.chat([{"role": "user", "content": "hi"}], "mock-echo", 64, 0.0)
    assert response["choices"][0]["message"]["content"].startswith("Mock reply")


def _openai_payload():
    return {
        "id": "chatcmpl-abc",
        "object": "chat.completion",
        "created": 1700000000,
        "model": "gpt-4o-mini",
        "choices": [{"index": 0,
                     "message": {"role": "assistant", "content": "Hello there"},
                     "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 5, "completion_tokens": 2, "total_tokens": 7},
    }


async def test_openai_success():
    def handler(request):
        assert request.url.path == "/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer sk-test"
        return httpx.Response(200, json=_openai_payload())

    provider = OpenAIProvider("sk-test", transport=httpx.MockTransport(handler))
    response = await provider.chat([{"role": "user", "content": "hi"}],
                                   "gpt-4o-mini", 64, 0.0)
    assert response["choices"][0]["message"]["content"] == "Hello there"
    assert response["usage"]["total_tokens"] == 7


async def test_openai_500_is_retryable():
    def handler(request):
        return httpx.Response(500, json={"error": "boom"})

    provider = OpenAIProvider("sk-test", transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as exc_info:
        await provider.chat([{"role": "user", "content": "hi"}], "gpt-4o-mini", 64, 0.0)
    assert exc_info.value.retryable is True


async def test_openai_429_is_retryable():
    def handler(request):
        return httpx.Response(429, json={"error": "slow down"})

    provider = OpenAIProvider("sk-test", transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as exc_info:
        await provider.chat([{"role": "user", "content": "hi"}], "gpt-4o-mini", 64, 0.0)
    assert exc_info.value.retryable is True


async def test_openai_400_is_not_retryable():
    def handler(request):
        return httpx.Response(400, json={"error": "bad request"})

    provider = OpenAIProvider("sk-test", transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as exc_info:
        await provider.chat([{"role": "user", "content": "hi"}], "gpt-4o-mini", 64, 0.0)
    assert exc_info.value.retryable is False


async def test_anthropic_message_mapping():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        assert request.headers["x-api-key"] == "sk-ant-test"
        assert request.headers["anthropic-version"] == "2023-06-01"
        return httpx.Response(200, json={
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "content": [{"type": "text", "text": "Bonjour"}],
            "model": "claude-haiku",
            "stop_reason": "end_turn",
            "usage": {"input_tokens": 9, "output_tokens": 3},
        })

    provider = AnthropicProvider("sk-ant-test", transport=httpx.MockTransport(handler))
    response = await provider.chat(
        [{"role": "system", "content": "Be brief."},
         {"role": "user", "content": "Say hello"}],
        "claude-haiku", 64, 0.0)
    assert seen["body"]["system"] == "Be brief."
    assert seen["body"]["messages"] == [{"role": "user", "content": "Say hello"}]
    assert response["choices"][0]["message"]["content"] == "Bonjour"
    assert response["usage"] == {"prompt_tokens": 9, "completion_tokens": 3,
                                 "total_tokens": 12}
    assert response["object"] == "chat.completion"


async def test_anthropic_500_is_retryable():
    def handler(request):
        return httpx.Response(500, json={"error": "boom"})

    provider = AnthropicProvider("sk-ant-test", transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as exc_info:
        await provider.chat([{"role": "user", "content": "hi"}], "claude-haiku", 64, 0.0)
    assert exc_info.value.retryable is True


async def test_ollama_mapping():
    def handler(request):
        assert request.url.path == "/api/chat"
        return httpx.Response(200, json={
            "model": "llama3",
            "created_at": "2026-01-01T00:00:00Z",
            "message": {"role": "assistant", "content": "Local answer"},
            "done": True,
            "prompt_eval_count": 8,
            "eval_count": 4,
        })

    provider = OllamaProvider(transport=httpx.MockTransport(handler))
    response = await provider.chat([{"role": "user", "content": "hi"}],
                                   "llama3", 64, 0.0)
    assert response["choices"][0]["message"]["content"] == "Local answer"
    assert response["usage"] == {"prompt_tokens": 8, "completion_tokens": 4,
                                 "total_tokens": 12}


async def test_ollama_connection_error_is_retryable():
    def handler(request):
        raise httpx.ConnectError("connection refused")

    provider = OllamaProvider(transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as exc_info:
        await provider.chat([{"role": "user", "content": "hi"}], "llama3", 64, 0.0)
    assert exc_info.value.retryable is True


def test_http_failover_gateway_object(client, team_key):
    response = chat(client, team_key, model="mock-failover")
    assert response.status_code == 200
    body = response.json()
    assert body["gateway"]["provider"] == "mock"
    assert body["gateway"]["attempts"] == 2


def test_http_all_fail_502(tmp_path):
    settings = Settings(
        database_path=str(tmp_path / "test.db"),
        admin_api_key=ADMIN_KEY,
        mock_dead_always_fail=True,
    )
    from fastapi.testclient import TestClient

    app = create_app(settings=settings, seed_demo=False)
    with TestClient(app) as client:
        key = client.post(
            "/admin/teams", json={"name": "T", "budget_tokens": 100000},
            headers={"X-Admin-Key": ADMIN_KEY}).json()["api_key"]
        response = chat(client, key, model="mock-dead")
        assert response.status_code == 502
        assert response.json()["error"]["type"] == "provider_error"
