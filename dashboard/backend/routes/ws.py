"""WebSocket endpoint for live decision streaming.

Clients connect to /ws and receive new decisions as JSON as they land in
decisions:raw. Uses XREAD BLOCK to avoid busy-polling.
"""

import asyncio
import json
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from redis.asyncio import Redis

from ..redis_client import get_redis_dep

router = APIRouter()

STREAM_KEY = "decisions:raw"


@router.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await websocket.accept()
    redis: Redis | None = None

    try:
        redis = await get_redis_dep()
        last_id = "$"  # Start from latest

        while True:
            try:
                entries = await redis.xread(
                    {STREAM_KEY: last_id},
                    block=5000,  # 5s block
                    count=50,
                )
            except Exception:
                # Redis disconnected — reconnect
                try:
                    redis = await get_redis_dep()
                except Exception:
                    await asyncio.sleep(5)
                continue

            if entries:
                for _stream_name, messages in entries:
                    for msg_id, fields in messages:
                        raw = fields.get("data", "{}")
                        try:
                            data = json.loads(raw)
                        except json.JSONDecodeError:
                            data = {"error": "invalid json", "raw": raw}
                        data["stream_id"] = msg_id

                        await websocket.send_json(data)
                        last_id = msg_id

            # Check if client is still connected
            try:
                await asyncio.wait_for(websocket.receive_text(), timeout=0.001)
                # Client sent something — ignore (one-way push only)
            except asyncio.TimeoutError:
                pass

    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        pass  # Redis connection is module-level singleton, don't close it
