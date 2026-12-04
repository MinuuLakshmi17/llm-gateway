"""Token bucket rate limiting.

One bucket per team and one per team plus model. A request costs one
bucket token. The Redis bucket uses a Lua script so the check and the
decrement are atomic. When Redis is unset or unreachable, the in-memory
bucket takes over with the same interface and the same semantics, and
startup never fails because Redis is down.
"""

import asyncio
import math
import time

RATE_LIMIT_LUA = """
local tokens = tonumber(redis.call('GET', KEYS[1] .. ':tokens') or ARGV[2])
local last = tonumber(redis.call('GET', KEYS[1] .. ':ts') or ARGV[3])
local now = tonumber(ARGV[3])
local rate = tonumber(ARGV[1])
local capacity = tonumber(ARGV[2])
local elapsed = math.max(0, now - last)
tokens = math.min(capacity, tokens + elapsed * rate)
local cost = tonumber(ARGV[4])
if tokens >= cost then
  redis.call('SET', KEYS[1] .. ':tokens', tokens - cost)
  redis.call('SET', KEYS[1] .. ':ts', now)
  return 1
else
  redis.call('SET', KEYS[1] .. ':tokens', tokens)
  redis.call('SET', KEYS[1] .. ':ts', now)
  return 0
end
"""


class InMemoryTokenBucket:
    """Token bucket kept in process memory.

    Refill rate and burst can be set per key, so each team can have its
    own limits. Keys that never set them use the bucket defaults.
    """

    def __init__(self, refill_per_sec: float, burst: int):
        self.refill = refill_per_sec
        self.burst = burst
        self._buckets: dict[str, list] = {}
        self._lock = asyncio.Lock()

    def _params(self, key, refill, burst):
        stored = self._buckets.get(key)
        if stored is None:
            return (refill if refill is not None else self.refill,
                    burst if burst is not None else self.burst)
        if refill is not None:
            stored[2] = refill
        if burst is not None:
            stored[3] = burst
        return stored[2], stored[3]

    async def allow(self, key: str, cost: int = 1, refill=None, burst=None) -> bool:
        now = time.monotonic()
        async with self._lock:
            rate, capacity = self._params(key, refill, burst)
            tokens, last = self._buckets.get(key, (float(capacity), now))[:2]
            tokens = min(float(capacity), tokens + (now - last) * rate)
            if tokens >= cost:
                self._buckets[key] = [tokens - cost, now, rate, capacity]
                return True
            self._buckets[key] = [tokens, now, rate, capacity]
            return False

    async def retry_after(self, key: str, cost: int = 1, refill=None, burst=None) -> float:
        now = time.monotonic()
        async with self._lock:
            rate, capacity = self._params(key, refill, burst)
            tokens, last = self._buckets.get(key, (float(capacity), now))[:2]
            tokens = min(float(capacity), tokens + (now - last) * rate)
        if tokens >= cost:
            return 0.0
        if rate <= 0:
            return 60.0
        return max(1.0, math.ceil((cost - tokens) / rate))


class RedisTokenBucket:
    """Token bucket backed by Redis, atomic through a Lua script."""

    def __init__(self, client, refill_per_sec: float, burst: int):
        self.client = client
        self.refill = refill_per_sec
        self.burst = burst

    async def allow(self, key: str, cost: int = 1, refill=None, burst=None) -> bool:
        now = time.time()
        rate = refill if refill is not None else self.refill
        capacity = burst if burst is not None else self.burst
        result = await self.client.eval(
            RATE_LIMIT_LUA, 1, f"ratelimit:{key}",
            rate, capacity, now, cost,
        )
        return result == 1

    async def retry_after(self, key: str, cost: int = 1, refill=None, burst=None) -> float:
        rate = refill if refill is not None else self.refill
        capacity = burst if burst is not None else self.burst
        raw_tokens = await self.client.get(f"ratelimit:{key}:tokens")
        raw_ts = await self.client.get(f"ratelimit:{key}:ts")
        now = time.time()
        tokens = float(raw_tokens) if raw_tokens is not None else float(capacity)
        last = float(raw_ts) if raw_ts is not None else now
        tokens = min(float(capacity), tokens + max(0.0, now - last) * rate)
        if tokens >= cost:
            return 0.0
        if rate <= 0:
            return 60.0
        return max(1.0, math.ceil((cost - tokens) / rate))


async def create_limiter(settings):
    """Build the limiter. Returns (limiter, backend name).

    Redis is used only when REDIS_URL is set and Redis answers a ping.
    Anything else falls back to the in-memory bucket.
    """
    if settings.redis_url:
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(settings.redis_url, socket_timeout=2)
            await client.ping()
            return RedisTokenBucket(client, settings.rate_refill_per_sec,
                                    settings.rate_burst), "redis"
        except Exception:
            pass
    return (InMemoryTokenBucket(settings.rate_refill_per_sec,
                                settings.rate_burst), "memory")
