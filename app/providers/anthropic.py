"""Anthropic provider: POST /v1/messages, mapped to OpenAI shape."""

import httpx

from .base import ProviderError, openai_response


class AnthropicProvider:
    name = "anthropic"

    def __init__(self, api_key, base_url="https://api.anthropic.com",
                 version="2023-06-01", transport=None):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self.version = version
        self._transport = transport

    @staticmethod
    def _to_anthropic(messages):
        system_parts = []
        convo = []
        for message in messages:
            if message.get("role") == "system":
                system_parts.append(message.get("content", ""))
            else:
                convo.append({"role": message.get("role", "user"),
                              "content": message.get("content", "")})
        return " ".join(system_parts) if system_parts else None, convo

    async def chat(self, messages, model, max_tokens, temperature):
        system, convo = self._to_anthropic(messages)
        body = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "messages": convo,
        }
        if system:
            body["system"] = system
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, transport=self._transport, timeout=30.0
            ) as client:
                response = await client.post(
                    "/v1/messages",
                    json=body,
                    headers={
                        "x-api-key": self.api_key,
                        "anthropic-version": self.version,
                        "content-type": "application/json",
                    },
                )
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise ProviderError(f"Anthropic unreachable: {exc}", "anthropic")
        if response.status_code == 429:
            raise ProviderError("Anthropic rate limited the request", "anthropic", 429)
        if response.status_code >= 500:
            raise ProviderError(
                f"Anthropic returned HTTP {response.status_code}", "anthropic",
                response.status_code)
        if response.status_code >= 400:
            raise ProviderError(
                f"Anthropic rejected the request: HTTP {response.status_code}",
                "anthropic", response.status_code, retryable=False)
        data = response.json()
        text = "".join(
            block.get("text", "")
            for block in data.get("content", [])
            if block.get("type") == "text"
        )
        usage = data.get("usage", {})
        prompt_tokens = usage.get("input_tokens", 0)
        completion_tokens = usage.get("output_tokens", 0)
        stop_reason = data.get("stop_reason") or "stop"
        finish = "stop" if stop_reason in ("end_turn", "stop_sequence") else stop_reason
        return openai_response(model, text, prompt_tokens, completion_tokens, finish)
