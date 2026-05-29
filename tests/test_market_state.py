"""Phase 3 — per-ticker market sorted set + price_change math."""
import json

import pytest

from src.models.inbound import InboundMarketSnapshot
from src.state.store import WINDOW_1H_MS, TickerStateStore

NOW_MS = 1_748_443_380_000


def _snap(price: float) -> InboundMarketSnapshot:
    return InboundMarketSnapshot(
        id="dexscreener:JUP:1",
        channel="JUPmint",
        tickers_mentioned=["JUP"],
        price_usd=price,
        volume_24h=1_000_000.0,
        liquidity_usd=500_000.0,
        buy_sell_ratio=1.1,
        price_change_24h=0.0,
    )


@pytest.mark.asyncio
async def test_record_market_snapshot_writes_sorted_set_entry(redis_client):
    store = TickerStateStore(redis_client)
    await store.record_market_snapshot("JUP", _snap(1.00), now_ms=NOW_MS)

    zkey = store.market_key("JUP")
    raw = await redis_client.zrange(zkey, 0, -1, withscores=True)
    assert len(raw) == 1
    member, score = raw[0]
    assert score == NOW_MS
    parsed = json.loads(member.decode())
    assert parsed["price_usd"] == 1.00
    assert parsed["liquidity_usd"] == 500_000.0


@pytest.mark.asyncio
async def test_eviction_drops_market_entries_older_than_one_hour(redis_client):
    store = TickerStateStore(redis_client)
    zkey = store.market_key("JUP")
    # Seed something far in the past; the next write should drop it.
    await redis_client.zadd(zkey, {b'{"price_usd":0.5}': NOW_MS - 2 * WINDOW_1H_MS})
    assert await redis_client.zcard(zkey) == 1

    await store.record_market_snapshot("JUP", _snap(0.6), now_ms=NOW_MS)

    remaining = await redis_client.zrange(zkey, 0, -1, withscores=True)
    assert len(remaining) == 1
    assert remaining[0][1] == NOW_MS


@pytest.mark.asyncio
async def test_price_change_5m_matches_hand_calc(redis_client):
    """
    Snapshots at t-7m, t-3m, and t (the last is the 'latest').
      t-7m  price=1.00  → anchor for 5m change (oldest still within 5m? no, it's at 7m;
                          for 5m change, we anchor on the oldest entry whose age >= 5m)
      t-3m  price=1.10  → within 5m
      t    price=1.20

    Anchor logic: the oldest entry with score <= ts - 5m is used as the 5m anchor.
    So price_change_5m = (1.20 - 1.00) / 1.00 = 0.20.
    price_change_1h same anchor → 0.20.
    """
    store = TickerStateStore(redis_client)
    await store.record_market_snapshot("JUP", _snap(1.00), now_ms=NOW_MS - 7 * 60_000)
    await store.record_market_snapshot("JUP", _snap(1.10), now_ms=NOW_MS - 3 * 60_000)
    await store.record_market_snapshot("JUP", _snap(1.20), now_ms=NOW_MS)

    windows = await store.compute_market_windows("JUP", now_ms=NOW_MS)

    assert windows.latest_price_usd == pytest.approx(1.20)
    assert windows.price_change_5m == pytest.approx(0.20, rel=1e-6)
    assert windows.price_change_1h == pytest.approx(0.20, rel=1e-6)


@pytest.mark.asyncio
async def test_price_change_returns_none_with_only_one_snapshot(redis_client):
    """Single snapshot can't compute a delta — anchor falls back to the same entry."""
    store = TickerStateStore(redis_client)
    await store.record_market_snapshot("JUP", _snap(1.00), now_ms=NOW_MS)

    windows = await store.compute_market_windows("JUP", now_ms=NOW_MS)

    assert windows.latest_price_usd == pytest.approx(1.00)
    # No older anchor → price_change_* is None (engine just started).
    assert windows.price_change_5m is None
    assert windows.price_change_1h is None


@pytest.mark.asyncio
async def test_refresh_market_writes_hash_fields(redis_client):
    store = TickerStateStore(redis_client)
    await store.record_market_snapshot("JUP", _snap(1.00), now_ms=NOW_MS - 10 * 60_000)
    await store.record_market_snapshot("JUP", _snap(1.05), now_ms=NOW_MS)

    windows = await store.refresh_market("JUP", now_ms=NOW_MS)

    state = await store.get_snapshot("JUP")
    assert "price_change_5m" in state
    assert float(state["price_change_5m"]) == pytest.approx(windows.price_change_5m)
    assert float(state["price_change_1h"]) == pytest.approx(windows.price_change_1h)
