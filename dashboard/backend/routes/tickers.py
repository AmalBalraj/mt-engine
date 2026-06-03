"""Tickers API — reads from `engine:state:{TICKER}` hashes."""

import json
from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Query, HTTPException
from redis.asyncio import Redis

from ..redis_client import get_redis_dep
from ..config_reader import read_watchlist
from ..schemas import TickerState, MarketSnapshot

router = APIRouter(prefix="/api/tickers", tags=["tickers"])


def _float_or_none(v: Optional[str]) -> Optional[float]:
    if v is None:
        return None
    try:
        return float(v)
    except (ValueError, TypeError):
        return None


def _int_or_none(v: Optional[str]) -> Optional[int]:
    if v is None:
        return None
    try:
        return int(v)
    except (ValueError, TypeError):
        return None


def _dt_or_none(v: Optional[str]) -> Optional[datetime]:
    if not v:
        return None
    try:
        return datetime.fromisoformat(v.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


def _json_or_none(v: Optional[str]) -> Optional[dict]:
    if not v:
        return None
    try:
        return json.loads(v)
    except (json.JSONDecodeError, TypeError):
        return None


def enrich_ticker_state(ticker: str, raw: dict) -> TickerState:
    """Parse raw hash fields into a TickerState, enriching from watchlist."""
    watchlist = read_watchlist()
    wl_entry = watchlist.get(ticker.upper(), {})

    return TickerState(
        ticker=ticker,
        composite_score=_float_or_none(raw.get("composite_score")),
        last_decision=raw.get("last_decision"),
        last_decision_at=_dt_or_none(raw.get("last_decision_at")),
        latest_price_usd=_float_or_none(raw.get("latest_price_usd")),
        price_change_5m=_float_or_none(raw.get("price_change_5m")),
        price_change_1h=_float_or_none(raw.get("price_change_1h")),
        price_change_24h=_float_or_none(raw.get("price_change_24h")),
        liquidity_usd=_float_or_none(raw.get("liquidity_usd")),
        volume_24h=_float_or_none(raw.get("volume_24h")),
        buy_sell_ratio=_float_or_none(raw.get("buy_sell_ratio")),
        market_updated_at=_dt_or_none(raw.get("market_updated_at")),
        sentiment_avg_5m=_float_or_none(raw.get("sentiment_avg_5m")),
        sentiment_avg_15m=_float_or_none(raw.get("sentiment_avg_15m")),
        sentiment_avg_1h=_float_or_none(raw.get("sentiment_avg_1h")),
        sentiment_momentum_5m=_float_or_none(raw.get("sentiment_momentum_5m")),
        mention_count_5m=_int_or_none(raw.get("mention_count_5m")),
        mention_count_15m=_int_or_none(raw.get("mention_count_15m")),
        mention_count_1h=_int_or_none(raw.get("mention_count_1h")),
        velocity_zscore=_float_or_none(raw.get("velocity_zscore")),
        source_breakdown_5m=_json_or_none(raw.get("source_breakdown_5m")),
        source_sentiment_5m=_json_or_none(raw.get("source_sentiment_5m")),
        name=wl_entry.get("name"),
        market_cap_usd=wl_entry.get("market_cap_usd"),
        mint_address=wl_entry.get("mint_address"),
    )


@router.get("", response_model=list[TickerState])
async def get_all_tickers(redis: Redis = Depends(get_redis_dep)):
    """All ticker states from engine:state:* hashes.

    Returns every ticker that has engine state. Use the watchlist to fill in
    names, market caps, etc. This is the source for the ticker grid panel.
    """
    tickers = []
    cursor = 0
    while True:
        cursor, keys = await redis.scan(cursor, match="engine:state:*", count=200)
        for key in keys:
            ticker = key.replace("engine:state:", "")
            raw = await redis.hgetall(key)
            if raw:
                tickers.append(enrich_ticker_state(ticker, raw))
        if cursor == 0:
            break

    # Sort by last_decision_at desc (most active first), then by ticker
    tickers.sort(
        key=lambda t: (
            t.last_decision_at is not None,
            t.last_decision_at or datetime.min.replace(tzinfo=timezone.utc),
        ),
        reverse=True,
    )
    return tickers


@router.get("/{ticker}", response_model=TickerState)
async def get_ticker(ticker: str, redis: Redis = Depends(get_redis_dep)):
    """Single ticker state detail."""
    raw = await redis.hgetall(f"engine:state:{ticker.upper()}")
    if not raw:
        raise HTTPException(status_code=404, detail=f"No state for {ticker}")
    return enrich_ticker_state(ticker.upper(), raw)


@router.get("/{ticker}/history", response_model=list[MarketSnapshot])
async def get_ticker_history(
    ticker: str,
    redis: Redis = Depends(get_redis_dep),
    count: int = Query(default=200, ge=1, le=2000),
    minutes: int = Query(default=60, ge=5, le=1440),
):
    """Market snapshots for a ticker from `market:raw`.

    Filters to entries that mention this ticker in the raw_metadata.
    Returns price, volume, liquidity over time for charting.
    """
    market_key = "market:raw"
    # Read a large window, filter client-side
    entries = await redis.xrevrange(market_key, count=count * 5)
    snapshots = []
    for entry_id, fields in entries:
        raw = fields.get("data", "{}")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        # Check if this entry is for our ticker
        meta = data.get("raw_metadata", {})
        pair_ticker = data.get("ticker", "").upper()
        if pair_ticker != ticker.upper():
            continue

        # Parse timestamp from stream id (format: timestamp-sequence)
        ts_str = entry_id.split("-")[0]
        try:
            ts = datetime.fromtimestamp(int(ts_str) / 1000.0, tz=timezone.utc)
        except (ValueError, TypeError):
            continue

        snapshots.append(MarketSnapshot(
            timestamp=ts,
            price_usd=meta.get("price_usd") or data.get("price_usd"),
            volume_24h=meta.get("volume_24h") or data.get("volume_24h"),
            liquidity_usd=meta.get("liquidity_usd") or data.get("liquidity_usd"),
            market_cap=meta.get("market_cap") or data.get("market_cap"),
        ))
        if len(snapshots) >= count:
            break

    # Return in chronological order
    snapshots.reverse()
    return snapshots
