"""Trending API — velocity spikes and mention surge detection."""

import json
from fastapi import APIRouter, Depends, Query
from redis.asyncio import Redis

from ..redis_client import get_redis_dep
from ..schemas import TrendingTicker

router = APIRouter(prefix="/api/trending", tags=["trending"])

VELOCITY_PREFIX = "velocity:snapshot:"


@router.get("", response_model=list[TrendingTicker])
async def get_trending(
    redis: Redis = Depends(get_redis_dep),
    min_zscore: float = Query(default=0.0, ge=0.0),
    limit: int = Query(default=20, ge=1, le=100),
):
    """Tickers ranked by velocity zscore (highest first).

    Reads `velocity:snapshot:{TICKER}` keys from the scraper.
    A spike = zscore > 2.0.
    """
    tickers = []
    cursor = 0
    while True:
        cursor, keys = await redis.scan(cursor, match=f"{VELOCITY_PREFIX}*", count=200)
        for key in keys:
            raw = await redis.get(key)
            if not raw:
                continue
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                continue

            zscore = float(data.get("zscore", 0))
            if zscore < min_zscore:
                continue

            tickers.append(TrendingTicker(
                ticker=key.replace(VELOCITY_PREFIX, ""),
                mention_count=int(data.get("mention_count", 0)),
                mentions_per_minute=float(data.get("mentions_per_minute", 0)),
                zscore=zscore,
                window_counts=data.get("window_counts", {}),
                sources=data.get("sources", {}),
            ))

            if len(tickers) >= 200:
                break
        if cursor == 0:
            break

    # Sort by zscore descending
    tickers.sort(key=lambda t: t.zscore, reverse=True)
    return tickers[:limit]
