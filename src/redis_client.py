import redis.asyncio as redis

from config.settings import RedisSettings


def build_redis_client(settings: RedisSettings) -> redis.Redis:
    return redis.Redis(
        host=settings.host,
        port=settings.port,
        password=settings.password or None,
        db=settings.db,
        decode_responses=False,
    )
