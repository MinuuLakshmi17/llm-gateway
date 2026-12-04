"""Mock provider: in-process canned responses for tests and the demo.

Configurable to fail the first N calls or to always fail, so failover
can be exercised without any real provider. Never calls a network.
"""

import asyncio

from .base import ProviderError, estimate_tokens, openai_response


class MockProvider:
    name = "mock"

    def __init__(self, fail_count=0, always_fail=False, instance_name="mock"):
        self.fail_count = fail_count
        self.always_fail = always_fail
        self.name = instance_name
        self.calls = 0
        self._lock = asyncio.Lock()

    async def chat(self, messages, model, max_tokens, temperature):
        async with self._lock:
            self.calls += 1
            call_number = self.calls
        if self.always_fail or call_number <= self.fail_count:
            raise ProviderError(
                f"Mock provider {self.name} failed on call {call_number}",
                self.name)
        last_user = ""
        for message in reversed(messages):
            if message.get("role") == "user":
                last_user = message.get("content", "")
                break
        content = (
            f"Mock reply to your {len(messages)} message(s). "
            f"Last message: {last_user[:120]}"
        )
        prompt_tokens = sum(
            estimate_tokens(m.get("content", "")) for m in messages
        )
        completion_tokens = estimate_tokens(content)
        return openai_response(model, content, prompt_tokens, completion_tokens)
