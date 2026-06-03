"""Decisions API — reads from the `decisions:raw` stream."""

import json
from datetime import datetime
from fastapi import APIRouter, Depends, Query
from redis.asyncio import Redis

from ..redis_client import get_redis_dep
from ..schemas import Decision

router = APIRouter(prefix="/api/decisions", tags=["decisions"])

STREAM_KEY = "decisions:raw"


def _parse_decision_entry(entry: tuple) -> dict:
    """Parse a single stream entry: (id, {field: value})."""
    entry_id, fields = entry
    raw = fields.get("data", "{}")
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        data = {}
    data["stream_id"] = entry_id
    return data


async def _read_decisions(redis: Redis, count: int = 100) -> list[dict]:
    entries = await redis.xrevrange(STREAM_KEY, count=count)
    return [_parse_decision_entry(e) for e in entries]


@router.get("", response_model=list[dict])
async def get_decisions(
    redis: Redis = Depends(get_redis_dep),
    count: int = Query(default=100, ge=1, le=1000),
):
    """Get the most recent decisions. Color-code by action on the frontend."""
    entries = await redis.xrevrange(STREAM_KEY, count=count)
    return [_parse_decision_entry(e) for e in entries]


@router.get("/blocked", response_model=list[dict])
async def get_blocked_decisions(
    redis: Redis = Depends(get_redis_dep),
    count: int = Query(default=50, ge=1, le=500),
):
    """Decisions where the risk gate rejected or downgraded."""
    entries = await redis.xrevrange(STREAM_KEY, count=count * 2)  # oversample
    blocked = []
    for e in entries:
        d = _parse_decision_entry(e)
        rg = d.get("risk_gate", {})
        if isinstance(rg, dict):
            failed = rg.get("checks_failed", [])
            if failed:
                blocked.append(d)
        if len(blocked) >= count:
            break
    return blocked


@router.get("/{ticker}", response_model=list[dict])
async def get_ticker_decisions(
    ticker: str,
    redis: Redis = Depends(get_redis_dep),
    count: int = Query(default=50, ge=1, le=500),
):
    """Recent decisions for a specific ticker, newest first."""
    entries = await redis.xrevrange(STREAM_KEY, count=count * 4)
    matches = []
    for e in entries:
        d = _parse_decision_entry(e)
        if d.get("ticker", "").upper() == ticker.upper():
            matches.append(d)
        if len(matches) >= count:
            break
    return matches
