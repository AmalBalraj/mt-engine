import json
import time

import redis.asyncio as redis


class HeartbeatEmitter:
    """
    Per-component heartbeats stored at `engine:heartbeat:{component}` with a TTL.
    The health endpoint reads these and reports staleness when the TTL is gone.
    """

    KEY_PREFIX = "engine:heartbeat"

    def __init__(self, redis_client: redis.Redis, ttl: int = 90):
        self.redis = redis_client
        self.ttl = ttl

    async def emit(
        self,
        component: str,
        status: str = "running",
        details: dict | None = None,
    ) -> None:
        payload = json.dumps({
            "component": component,
            "status": status,
            "timestamp": time.time(),
            "details": details or {},
        })
        await self.redis.setex(f"{self.KEY_PREFIX}:{component}", self.ttl, payload)
