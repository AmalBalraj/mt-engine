"""
Phase 2 — per-ticker sentiment sorted-set bookkeeping.

Times are passed explicitly to record_sentiment / refresh_sentiment so the
window math is deterministic and doesn't depend on wall-clock.
"""
import json

import pytest

from src.state.store import (
    WINDOW_5M_MS,
    WINDOW_15M_MS,
    WINDOW_1H_MS,
    TickerStateStore,
)

NOW_MS = 1_748_443_380_000  # 2026-05-28T14:23:00Z, picked from ARCHITECTURE.md sample


@pytest.mark.asyncio
async def test_record_sentiment_writes_sorted_set_entry(redis_client):
    store = TickerStateStore(redis_client)
    await store.record_sentiment(
        "JUP", sentiment=0.8, weight=0.9, post_id="twitter:abc:1", now_ms=NOW_MS
    )

    zkey = store.sentiment_key("JUP")
    raw = await redis_client.zrange(zkey, 0, -1, withscores=True)
    assert len(raw) == 1
    member, score = raw[0]
    assert score == NOW_MS
    parsed = json.loads(member.decode())
    assert parsed["s"] == 0.8
    assert parsed["w"] == 0.9
    assert parsed["id"] == "twitter:abc:1"


@pytest.mark.asyncio
async def test_rolling_window_math_matches_hand_calc(redis_client):
    """
    Inject five posts at known offsets from NOW_MS, all with weight=1.0.

      t-3m   s=+0.50  → in 5m, 15m, 1h
      t-7m   s=+0.30  → in 15m, 1h (and in the prior-5m bucket for momentum)
      t-12m  s=-0.10  → in 15m, 1h
      t-40m  s=+0.80  → in 1h only
      t-90m  s=+0.99  → evicted (out of 1h)

    Hand calc:
      avg_5m  = 0.50
      avg_15m = (0.50 + 0.30 + (-0.10)) / 3 = 0.70 / 3 ≈ 0.2333
      avg_1h  = (0.50 + 0.30 + (-0.10) + 0.80) / 4 = 1.50 / 4 = 0.375
      momentum = avg_5m (=0.50) - avg(prior_5m: s=+0.30 alone) = 0.50 - 0.30 = 0.20
    """
    store = TickerStateStore(redis_client)

    posts = [
        (NOW_MS - 3 * 60_000, 0.50),
        (NOW_MS - 7 * 60_000, 0.30),
        (NOW_MS - 12 * 60_000, -0.10),
        (NOW_MS - 40 * 60_000, 0.80),
        (NOW_MS - 90 * 60_000, 0.99),
    ]
    for i, (ts, s) in enumerate(posts):
        await store.record_sentiment(
            "JUP",
            sentiment=s,
            weight=1.0,
            post_id=f"post:{i}",
            now_ms=ts,  # eviction uses ts - 1h; old entries written first are kept
        )

    windows = await store.compute_sentiment_windows("JUP", now_ms=NOW_MS)

    assert windows.avg_5m == pytest.approx(0.50, rel=1e-6)
    assert windows.avg_15m == pytest.approx((0.50 + 0.30 - 0.10) / 3, rel=1e-6)
    assert windows.avg_1h == pytest.approx((0.50 + 0.30 - 0.10 + 0.80) / 4, rel=1e-6)
    assert windows.momentum_5m == pytest.approx(0.50 - 0.30, rel=1e-6)
    assert windows.count_5m == 1
    assert windows.count_15m == 3
    assert windows.count_1h == 4


@pytest.mark.asyncio
async def test_eviction_drops_entries_older_than_one_hour(redis_client):
    store = TickerStateStore(redis_client)

    # Old entry far in the past — directly seeded so we can verify the *next*
    # record_sentiment evicts it.
    zkey = store.sentiment_key("JUP")
    await redis_client.zadd(zkey, {b'{"s":0.5,"w":1,"id":"old"}': NOW_MS - 2 * WINDOW_1H_MS})
    assert await redis_client.zcard(zkey) == 1

    # A new write must evict everything > 1h before its own ts.
    await store.record_sentiment(
        "JUP", sentiment=0.4, weight=1.0, post_id="new", now_ms=NOW_MS
    )
    members = await redis_client.zrange(zkey, 0, -1)
    assert len(members) == 1
    assert json.loads(members[0].decode())["id"] == "new"


@pytest.mark.asyncio
async def test_credibility_weighting_pulls_average(redis_client):
    """
    Two posts with opposite sentiment but very different credibility:
    the weighted average is dragged toward the credible author.
    """
    store = TickerStateStore(redis_client)

    await store.record_sentiment(
        "JUP", sentiment=+0.8, weight=0.9, post_id="cred_high", now_ms=NOW_MS - 60_000
    )
    await store.record_sentiment(
        "JUP", sentiment=-0.8, weight=0.1, post_id="cred_low", now_ms=NOW_MS - 60_000
    )

    windows = await store.compute_sentiment_windows("JUP", now_ms=NOW_MS)

    # Weighted: (0.8 * 0.9 + (-0.8) * 0.1) / (0.9 + 0.1) = (0.72 - 0.08) / 1.0 = 0.64
    expected = (0.8 * 0.9 + (-0.8) * 0.1) / (0.9 + 0.1)
    assert windows.avg_5m == pytest.approx(expected, rel=1e-6)
    # Unweighted would have been 0.0 — the weighting is the whole point.
    assert windows.avg_5m > 0.5


@pytest.mark.asyncio
async def test_refresh_sentiment_writes_hash_fields(redis_client):
    store = TickerStateStore(redis_client)
    await store.record_sentiment(
        "JUP", sentiment=0.6, weight=0.5, post_id="p1", now_ms=NOW_MS - 60_000
    )

    windows = await store.refresh_sentiment("JUP", now_ms=NOW_MS)

    state = await store.get_snapshot("JUP")
    assert float(state["sentiment_avg_5m"]) == pytest.approx(windows.avg_5m)
    assert float(state["sentiment_avg_15m"]) == pytest.approx(windows.avg_15m)
    assert float(state["sentiment_avg_1h"]) == pytest.approx(windows.avg_1h)
    assert float(state["sentiment_momentum_5m"]) == pytest.approx(windows.momentum_5m)
    assert int(state["mention_count_5m"]) == windows.count_5m
    assert int(state["mention_count_15m"]) == windows.count_15m
    assert int(state["mention_count_1h"]) == windows.count_1h


@pytest.mark.asyncio
async def test_window_boundaries_are_inclusive(redis_client):
    """A post exactly at the 5m boundary still counts in the 5m bucket."""
    store = TickerStateStore(redis_client)
    await store.record_sentiment(
        "JUP", sentiment=0.4, weight=1.0, post_id="boundary",
        now_ms=NOW_MS - WINDOW_5M_MS,
    )
    windows = await store.compute_sentiment_windows("JUP", now_ms=NOW_MS)
    assert windows.count_5m == 1
    assert windows.count_15m == 1
    assert windows.count_1h == 1
