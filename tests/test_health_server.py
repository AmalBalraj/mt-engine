import json

import aiohttp
import pytest

from src.health.heartbeat import HeartbeatEmitter
from src.health.server import EXPECTED_COMPONENTS, HealthServer


@pytest.mark.asyncio
async def test_healthz_returns_503_when_components_missing(redis_client, unused_tcp_port):
    server = HealthServer(redis_client, port=unused_tcp_port)
    await server.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{unused_tcp_port}/healthz") as resp:
                assert resp.status == 503
                body = await resp.json()
                assert body["status"] == "degraded"
                for c in EXPECTED_COMPONENTS:
                    assert body["components"][c]["status"] == "missing"
    finally:
        await server.stop()


@pytest.mark.asyncio
async def test_healthz_returns_200_when_all_components_heartbeat(redis_client, unused_tcp_port):
    heartbeat = HeartbeatEmitter(redis_client)
    for c in EXPECTED_COMPONENTS:
        await heartbeat.emit(c, status="running")

    server = HealthServer(redis_client, port=unused_tcp_port)
    await server.start()
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"http://127.0.0.1:{unused_tcp_port}/healthz") as resp:
                assert resp.status == 200
                body = await resp.json()
                assert body["status"] == "healthy"
                for c in EXPECTED_COMPONENTS:
                    assert body["components"][c]["status"] == "running"
                    assert "last_heartbeat_age_seconds" in body["components"][c]
    finally:
        await server.stop()
