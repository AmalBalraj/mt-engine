"""Async Redis client for dashboard backend.

Connects to the shared Redis instance that mt-scraper and mt-engine use.
All reads are read-only; no writes to engine/scraper keys.
"""

import redis.asyncio as aioredis
import os


def get_redis_url() -> str:
    host = os.environ.get("REDIS_HOST", "localhost")
    port = int(os.environ.get("REDIS_PORT", "6379"))
    password = os.environ.get("REDIS_PASSWORD", "Amal@1999")
    db = int(os.environ.get("REDIS_DB", "0"))
    return f"redis://:{password}@{host}:{port}/{db}"


async def get_redis() -> aioredis.Redis:
    """Create a new Redis connection with decode_responses=True.

    The engine/scraper write bytes (raw JSON strings in the `data` field),
    but the dashboard wants decoded Python strings everywhere.
    """
    return aioredis.Redis.from_url(
        get_redis_url(),
        decode_responses=True,
        max_connections=20,
    )


# Module-level singleton for dependency injection
_redis_pool: aioredis.Redis | None = None


async def init_redis():
    global _redis_pool
    _redis_pool = await get_redis()
    # Verify connectivity
    await _redis_pool.ping()


async def close_redis():
    global _redis_pool
    if _redis_pool:
        await _redis_pool.aclose()
        _redis_pool = None


def get_redis_dep() -> aioredis.Redis:
    """FastAPI dependency — returns the shared Redis pool."""
    assert _redis_pool is not None, "Redis not initialised"
    return _redis_pool
