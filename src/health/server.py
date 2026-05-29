import json
import time

import redis.asyncio as redis
from aiohttp import web

from src.health.heartbeat import HeartbeatEmitter

# Components the engine expects to see heartbeats for. Missing or stale entries
# make /healthz return 503 so docker healthchecks fail loudly.
EXPECTED_COMPONENTS = ("social-consumer", "market-consumer", "scorer", "publisher")
STALE_AFTER_SECONDS = 30


class HealthServer:
    def __init__(self, redis_client: redis.Redis, port: int = 8082):
        self.redis = redis_client
        self.port = port
        self.app = web.Application()
        self.app.router.add_get("/healthz", self.healthz)
        self._runner: web.AppRunner | None = None

    async def healthz(self, request: web.Request) -> web.Response:
        now = time.time()
        components: dict[str, dict] = {}
        all_ok = True
        try:
            await self.redis.ping()
        except Exception as e:
            return web.json_response(
                {"status": "unhealthy", "redis": str(e)}, status=503
            )

        for name in EXPECTED_COMPONENTS:
            raw = await self.redis.get(f"{HeartbeatEmitter.KEY_PREFIX}:{name}")
            if raw is None:
                components[name] = {"status": "missing"}
                all_ok = False
                continue
            data = json.loads(raw)
            age = now - float(data.get("timestamp", 0))
            entry = {
                "status": data.get("status", "unknown"),
                "last_heartbeat_age_seconds": round(age, 2),
                "details": data.get("details", {}),
            }
            if age > STALE_AFTER_SECONDS or entry["status"] != "running":
                entry["status"] = "stale" if age > STALE_AFTER_SECONDS else entry["status"]
                all_ok = False
            components[name] = entry

        body = {"status": "healthy" if all_ok else "degraded", "components": components}
        return web.json_response(body, status=200 if all_ok else 503)

    async def start(self) -> None:
        self._runner = web.AppRunner(self.app)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "0.0.0.0", self.port)
        await site.start()

    async def stop(self) -> None:
        if self._runner is not None:
            await self._runner.cleanup()
            self._runner = None
