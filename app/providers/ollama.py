"""Ollama provider: POST {base}/api/chat, mapped to OpenAI shape."""

import httpx

from .base import ProviderError, estimate_tokens, openai_response


class OllamaProvider:
    name = "ollama"

    def __init__(self, base_url="http://localhost:11434", transport=None):
        self.base_url = base_url.rstrip("/")
        self._transport = transport

    async def chat(self, messages, model, max_tokens, temperature):
        body = {
            "model": model,
            "messages": messages,
            "stream": False,
            "options": {"temperature": temperature, "num_predict": max_tokens},
        }
        try:
            async with httpx.AsyncClient(
                base_url=self.base_url, transport=self._transport, timeout=60.0
            ) as client:
                response = await client.post("/api/chat", json=body)
        except (httpx.ConnectError, httpx.TimeoutException) as exc:
            raise ProviderError(f"Ollama unreachable: {exc}", "ollama")
        if response.status_code == 429:
            raise ProviderError("Ollama rate limited the request", "ollama", 429)
        if response.status_code >= 500:
            raise ProviderError(
                f"Ollama returned HTTP {response.status_code}", "ollama",
                response.status_code)
        if response.status_code >= 400:
            raise ProviderError(
                f"Ollama rejected the request: HTTP {response.status_code}",
                "ollama", response.status_code, retryable=False)
        data = response.json()
        content = data.get("message", {}).get("content", "")
        prompt_tokens = data.get("prompt_eval_count") or sum(
            estimate_tokens(m.get("content", "")) for m in messages
        )
        completion_tokens = data.get("eval_count") or estimate_tokens(content)
        return openai_response(model, content, prompt_tokens, completion_tokens)
