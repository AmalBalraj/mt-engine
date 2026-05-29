"""Phase 3 — per-source sentiment sorted sets + 5m breakdown."""
import json

import pytest

from src.state.store import TickerStateStore

NOW_MS = 1_748_443_380_000


@pytest.mark.asyncio
async def test_per_source_sentiment_writes_to_dedicated_zset(redis_client):
    store = TickerStateStore(redis_client)
    await store.record_sentiment(
        "JUP",
        sentiment=0.5,
        weight=1.0,
        post_id="p1",
        source="twitter",
        now_ms=NOW_MS,
    )

    src_key = store.per_source_sentiment_key("JUP", "twitter")
    entries = await redis_client.zrange(src_key, 0, -1, withscores=True)
    assert len(entries) == 1
    member, score = entries[0]
    assert score == NOW_MS
    parsed = json.loads(member.decode())
    assert parsed["s"] == 0.5

    # The aggregate per-ticker zset also got the entry (shared shape).
    agg = await redis_client.zrange(store.sentiment_key("JUP"), 0, -1)
    assert len(agg) == 1


@pytest.mark.asyncio
async def test_compute_source_breakdown_5m(redis_client):
    store = TickerStateStore(redis_client)
    await store.record_sentiment(
        "JUP", sentiment=0.4, weight=1.0, post_id="t1", source="twitter", now_ms=NOW_MS - 60_000
    )
    await store.record_sentiment(
        "JUP", sentiment=0.6, weight=1.0, post_id="t2", source="twitter", now_ms=NOW_MS - 30_000
    )
    await store.record_sentiment(
        "JUP", sentiment=0.3, weight=1.0, post_id="tg1", source="telegram", now_ms=NOW_MS - 90_000
    )

    breakdown = await store.compute_source_breakdown("JUP", now_ms=NOW_MS)

    assert breakdown.counts["twitter"] == 2
    assert breakdown.counts["telegram"] == 1
    assert breakdown.counts["reddit"] == 0
    assert breakdown.avg_sentiment["twitter"] == pytest.approx(0.5, rel=1e-6)
    assert breakdown.avg_sentiment["telegram"] == pytest.approx(0.3, rel=1e-6)
    assert breakdown.avg_sentiment["reddit"] == 0.0


@pytest.mark.asyncio
async def test_refresh_source_breakdown_writes_hash_fields(redis_client):
    store = TickerStateStore(redis_client)
    await store.record_sentiment(
        "JUP", sentiment=0.5, weight=1.0, post_id="t1", source="twitter", now_ms=NOW_MS - 60_000
    )
    await store.refresh_source_breakdown("JUP", now_ms=NOW_MS)

    state = await store.get_snapshot("JUP")
    counts = json.loads(state["source_breakdown_5m"])
    sentiments = json.loads(state["source_sentiment_5m"])
    assert counts["twitter"] == 1
    assert sentiments["twitter"] == pytest.approx(0.5)
