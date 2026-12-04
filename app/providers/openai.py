"""OpenAI provider: POST {base}/v1/chat/completions with a Bearer key."""

import httpx

from .base import ProviderError


class OpenAIProvider:
    name = "openai"

    def __init__(self, api_key, base_url="https://api.openai.com", transport=None):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")
        self._transport = transport

    async def chat(self, messages, model, max_tokens, temperature):
        body = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, transport=self._transport, timeout=30.0
            ) as client:
                response = await client.post(
                    "/v1/chat/completions",
                    json=body,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise ProviderError(f"OpenAI unreachable: {exc}", "openai")
        if response.status_code == 429:
            raise ProviderError("OpenAI rate limited the request", "openai", 429)
        if response.status_code >= 500:
            raise ProviderError(
                f"OpenAI returned HTTP {response.status_code}", "openai",
                response.status_code)
        if response.status_code >= 400:
            raise ProviderError(
                f"OpenAI rejected the request: HTTP {response.status_code}",
                "openai", response.status_code, retryable=False)
        return response.json()
