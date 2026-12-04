"""Token bucket tests: refill, burst, deny, per-team isolation, Redis."""

import asyncio

import pytest
from fakeredis.aioredis import FakeRedis

from app.ratelimit import InMemoryTokenBucket, RedisTokenBucket, create_limiter
from app.config import Settings


async def test_inmemory_refill():
    bucket = InMemoryTokenBucket(refill_per_sec=5.0, burst=2)
    assert await bucket.allow("team-a") is True
    assert await bucket.allow("team-a") is True
    assert await bucket.allow("team-a") is False
    await asyncio.sleep(0.5)
    assert await bucket.allow("team-a") is True


async def test_inmemory_burst():
    bucket = InMemoryTokenBucket(refill_per_sec=0.0, burst=3)
    assert await bucket.allow("team-a") is True
    assert await bucket.allow("team-a") is True
    assert await bucket.allow("team-a") is True
    assert await bucket.allow("team-a") is False


async def test_inmemory_deny_and_retry_after():
    bucket = InMemoryTokenBucket(refill_per_sec=1.0, burst=1)
    assert await bucket.allow("team-a") is True
    assert await bucket.allow("team-a") is False
    wait = await bucket.retry_after("team-a")
    assert wait >= 1.0


async def test_inmemory_per_team_isolation():
    bucket = InMemoryTokenBucket(refill_per_sec=0.0, burst=1)
    assert await bucket.allow("team-a") is True
    assert await bucket.allow("team-a") is False
    assert await bucket.allow("team-b") is True
    assert await bucket.allow("team-b") is False


async def test_inmemory_per_key_refill_and_burst():
    bucket = InMemoryTokenBucket(refill_per_sec=5.0, burst=10)
    assert await bucket.allow("team-a", refill=0.0, burst=1) is True
    assert await bucket.allow("team-a", refill=0.0, burst=1) is False
    assert await bucket.allow("team-b") is True


async def test_redis_bucket_allow_deny_refill():
    client = FakeRedis()
    bucket = RedisTokenBucket(client, refill_per_sec=5.0, burst=2)
    assert await bucket.allow("team-a") is True
    assert await bucket.allow("team-a") is True
    assert await bucket.allow("team-a") is False
    assert await bucket.retry_after("team-a") >= 1.0
    await asyncio.sleep(0.5)
    assert await bucket.allow("team-a") is True


async def test_redis_bucket_per_team_isolation():
    client = FakeRedis()
    bucket = RedisTokenBucket(client, refill_per_sec=0.0, burst=1)
    assert await bucket.allow("team-a") is True
    assert await bucket.allow("team-a") is False
    assert await bucket.allow("team-b") is True


async def test_create_limiter_falls_back_when_redis_is_down():
    settings = Settings(redis_url="redis://127.0.0.1:6399/0")
    limiter, backend = await create_limiter(settings)
    assert backend == "memory"
    assert isinstance(limiter, InMemoryTokenBucket)


async def test_create_limiter_memory_when_no_redis_url():
    settings = Settings(redis_url=None)
    limiter, backend = await create_limiter(settings)
    assert backend == "memory"
    assert isinstance(limiter, InMemoryTokenBucket)
