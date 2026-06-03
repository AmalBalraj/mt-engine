"""Health API — engine /healthz proxy + Redis heartbeat direct reads."""

import json
import time
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Query
from redis.asyncio import Redis
import aiohttp

from ..redis_client import get_redis_dep
from ..schemas import HealthResponse, ComponentHealth

router = APIRouter(prefix="/api/health", tags=["health"])

ENGINE_HEALTH_URL = "http://localhost:8082/healthz"
HEARTBEAT_PREFIX = "engine:heartbeat:"
COMPONENTS = ["social-consumer", "market-consumer", "scorer", "publisher", "finbert"]
# scraper components live under different keys; include them if present
SCRAPER_COMPONENTS = ["scraper-social", "scraper-market", "scraper-velocity"]
STALE_THRESHOLD_SECONDS = 30

_start_time = time.time()


@router.get("", response_model=HealthResponse)
async def get_health(
    redis: Redis = Depends(get_redis_dep),
    include_scraper: bool = Query(default=True),
):
    """Aggregate health: engine /healthz + Redis heartbeats.

    Falls back gracefully if /healthz is unreachable.
    """
    components: dict[str, ComponentHealth] = {}
    engine_status = "unknown"

    # Try engine /healthz
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(ENGINE_HEALTH_URL, timeout=aiohttp.ClientTimeout(total=3)) as resp:
                if resp.status == 200:
                    engine_status = "running"
                    body = await resp.json()
                    for name, info in body.get("components", {}).items():
                        components[name] = ComponentHealth(
                            status=info.get("status", "unknown"),
                            last_heartbeat_age_seconds=info.get("last_heartbeat_age_seconds"),
                            details=info.get("details", {}),
                        )
                else:
                    engine_status = f"error ({resp.status})"
    except Exception:
        engine_status = "unreachable"

    # Fill in any missing engine components from Redis heartbeats
    for comp in COMPONENTS:
        if comp not in components:
            hb = await _read_heartbeat(redis, comp)
            if hb:
                components[comp] = hb

    # Scraper heartbeats (optional)
    if include_scraper:
        for comp in SCRAPER_COMPONENTS:
            hb = await _read_heartbeat(redis, comp)
            if hb:
                components[comp] = hb

    # Determine overall status
    any_stale = False
    any_down = False
    for c in components.values():
        if c.status == "running":
            age = c.last_heartbeat_age_seconds
            if age is not None and age > STALE_THRESHOLD_SECONDS:
                c.status = "stale"
                any_stale = True
        else:
            any_down = True

    if not components:
        overall = "unhealthy"
    elif any_down:
        overall = "unhealthy"
    elif any_stale:
        overall = "degraded"
    else:
        overall = "healthy"

    return HealthResponse(
        status=overall,
        components=components,
        uptime_seconds=time.time() - _start_time,
    )


async def _read_heartbeat(redis: Redis, component: str) -> ComponentHealth | None:
    """Read an individual component heartbeat from Redis."""
    try:
        raw = await redis.get(f"{HEARTBEAT_PREFIX}{component}")
        if not raw:
            return None
        data = json.loads(raw)
        last_ts = data.get("timestamp", 0)
        last_heartbeat_age_seconds = None
        if isinstance(last_ts, (int, float)) and last_ts > 0:
            last_heartbeat_age_seconds = time.time() - last_ts
        return ComponentHealth(
            status=data.get("status", "running"),
            last_heartbeat_age_seconds=last_heartbeat_age_seconds,
            details=data.get("details", {}),
        )
    except Exception:
        return None
