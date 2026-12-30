import os
import uuid
from unittest.mock import patch

import pytest
import redis.asyncio as redis

from packages.shared import rate_limiter
from packages.shared.rate_limiter import RedisRateLimiter


@pytest.mark.asyncio
async def test_rate_limiter_keeps_agent_quotas_isolated_when_redis_is_down() -> None:
    limiter = RedisRateLimiter(default_rate_limit=2, default_window_seconds=60)
    with patch("packages.shared.rate_limiter.get_redis_client", side_effect=OSError("offline")):
        assert (await limiter.check_rate_limit("agent-a")).allowed
        assert (await limiter.check_rate_limit("agent-a")).allowed
        assert not (await limiter.check_rate_limit("agent-a")).allowed
        assert (await limiter.check_rate_limit("agent-b")).allowed


@pytest.mark.asyncio
async def test_rate_limiter_applies_weighted_cost_in_local_fallback() -> None:
    agent_id = f"weighted-{uuid.uuid4()}"
    limiter = RedisRateLimiter(default_rate_limit=5, default_window_seconds=60)
    with patch("packages.shared.rate_limiter.get_redis_client", side_effect=OSError("offline")):
        first = await limiter.check_rate_limit(agent_id, cost=3)
        assert first.allowed and first.remaining == 2
        assert not (await limiter.check_rate_limit(agent_id, cost=3)).allowed
        final = await limiter.check_rate_limit(agent_id, cost=2)
        assert final.allowed and final.remaining == 0
        assert not (await limiter.check_rate_limit(agent_id)).allowed


@pytest.mark.asyncio
async def test_rate_limiter_rejects_invalid_or_over_limit_cost_without_redis() -> None:
    limiter = RedisRateLimiter(default_rate_limit=5, default_window_seconds=60)
    with patch(
        "packages.shared.rate_limiter.get_redis_client",
        side_effect=AssertionError("Redis should not be called"),
    ):
        with pytest.raises(ValueError, match="positive integer"):
            await limiter.check_rate_limit("weighted-invalid", cost=0)

        rejected = await limiter.check_rate_limit("weighted-too-large", cost=6)
        assert not rejected.allowed
        assert rejected.remaining == 0


@pytest.mark.asyncio
async def test_redis_rate_limiter_applies_weighted_cost_atomically(monkeypatch) -> None:
    url = os.getenv("MANDATE_TEST_REDIS_URL")
    if not url:
        pytest.skip("Real Redis integration test needs MANDATE_TEST_REDIS_URL")

    client = redis.Redis.from_url(url, decode_responses=True)
    agent_id = f"weighted-{uuid.uuid4()}"
    key = f"ratelimit:agent:{agent_id}:standard"
    await client.ping()
    monkeypatch.setattr(rate_limiter, "get_redis_client", lambda: client)
    limiter = RedisRateLimiter(default_rate_limit=5, default_window_seconds=60)
    try:
        first = await limiter.check_rate_limit(agent_id, cost=3)
        assert first.allowed and first.remaining == 2
        assert await client.zcard(key) == 3

        rejected = await limiter.check_rate_limit(agent_id, cost=3)
        assert not rejected.allowed
        assert await client.zcard(key) == 3

        final = await limiter.check_rate_limit(agent_id, cost=2)
        assert final.allowed and final.remaining == 0
        assert await client.zcard(key) == 5
        assert not (await limiter.check_rate_limit(agent_id)).allowed
    finally:
        await client.delete(key)
        await client.aclose()
