import pytest_asyncio
from fakeredis import aioredis as fake_aioredis


@pytest_asyncio.fixture
async def redis_client():
    client = fake_aioredis.FakeRedis(decode_responses=False)
    try:
        yield client
    finally:
        await client.aclose()
