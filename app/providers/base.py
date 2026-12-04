"""Provider interface and shared response helpers."""

import time
import uuid


class ProviderError(Exception):
    """A provider call failed. retryable says whether failover should try
    the next provider in the chain."""

    def __init__(self, message, provider, status_code=502, retryable=True):
        super().__init__(message)
        self.message = message
        self.provider = provider
        self.status_code = status_code
        self.retryable = retryable


class BaseProvider:
    name = "base"

    async def chat(self, messages, model, max_tokens, temperature):
        """Return an OpenAI compatible chat completion dict."""
        raise NotImplementedError


def openai_response(model, content, prompt_tokens, completion_tokens,
                    finish_reason="stop"):
    return {
        "id": f"chatcmpl-{uuid.uuid4().hex[:24]}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": model,
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": finish_reason,
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


def estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)
