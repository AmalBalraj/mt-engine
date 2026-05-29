import json

import pytest

from src.consumers.base import StreamConsumer
from src.consumers.social import SocialMessageHandler
from src.health.heartbeat import HeartbeatEmitter
from src.publisher.scored import ScoredPostPublisher
from src.sentiment.vader import VaderScorer
from src.state.store import TickerStateStore


def _make_consumer(redis_client, store, watchlist):
    return StreamConsumer(
        redis_client=redis_client,
        stream_key="social:raw",
        group="sentiment-engine",
        consumer_name="test",
        component_name="social-consumer",
        handler=SocialMessageHandler(
            store=store,
            watchlist=watchlist,
            scorer=VaderScorer(),
            scored_publisher=ScoredPostPublisher(redis_client),
        ),
        heartbeat=HeartbeatEmitter(redis_client),
        block_ms=10,
    )


def _bullish_payload(post_id="twitter:abc:1", tickers=None, body=None):
    return json.dumps(
        {
            "id": post_id,
            "source": "twitter",
            "channel": "search:$JUP",
            "body": body or "$JUP looking absolutely amazing, huge volume, super bullish!",
            "tickers_mentioned": tickers if tickers is not None else ["JUP"],
            "author": {"username": "alice", "credibility": 0.8},
            "raw_score": 10,
            "created_at": "2026-05-28T14:22:00+00:00",
        }
    )


@pytest.mark.asyncio
async def test_social_consumer_scores_bullish_post_end_to_end(redis_client):
    store = TickerStateStore(redis_client)
    consumer = _make_consumer(redis_client, store, {"JUP"})
    await consumer.ensure_group()

    await redis_client.xadd("social:raw", {"data": _bullish_payload()})

    processed = await consumer.read_once()
    assert processed == 1

    # Mention counters still bumped.
    state = await store.get_snapshot("JUP")
    assert state["mentions:twitter"] == "1"
    assert state["mentions:total"] == "1"

    # New Phase 2 fields on the hash, non-zero because the post is positive.
    assert float(state["sentiment_avg_5m"]) > 0.3
    assert float(state["sentiment_avg_15m"]) > 0.3
    assert float(state["sentiment_avg_1h"]) > 0.3
    assert int(state["mention_count_5m"]) == 1
    assert int(state["mention_count_15m"]) == 1
    assert int(state["mention_count_1h"]) == 1

    # social:scored stream got an entry.
    scored_entries = await redis_client.xrange("social:scored")
    assert len(scored_entries) == 1
    _id, fields = scored_entries[0]
    scored = json.loads(fields[b"data"])
    assert scored["post_id"] == "twitter:abc:1"
    assert scored["tickers"] == ["JUP"]
    assert scored["sentiment"] > 0.3
    assert scored["model_used"] == "vader"
    assert scored["credibility"] == 0.8

    # Entry was ACK'd: a second read returns nothing.
    assert await consumer.read_once() == 0


@pytest.mark.asyncio
async def test_social_consumer_skips_unwatched_ticker(redis_client):
    store = TickerStateStore(redis_client)
    consumer = _make_consumer(redis_client, store, {"JUP"})
    await consumer.ensure_group()

    payload = json.dumps({
        "id": "twitter:abc:2",
        "source": "twitter",
        "channel": "search:$XYZ",
        "body": "$XYZ moon, amazing, very bullish",
        "tickers_mentioned": ["XYZ"],
        "created_at": "2026-05-28T14:22:00+00:00",
    })
    await redis_client.xadd("social:raw", {"data": payload})

    processed = await consumer.read_once()
    assert processed == 1  # handler ran (and no-op'd), entry ack'd

    state = await store.get_snapshot("XYZ")
    assert state == {}
    # And no scored post was emitted.
    assert await redis_client.xlen("social:scored") == 0


@pytest.mark.asyncio
async def test_social_consumer_drops_neutral_post(redis_client):
    """|compound| < 0.1 is dropped before any state-store side effect."""
    store = TickerStateStore(redis_client)
    consumer = _make_consumer(redis_client, store, {"JUP"})
    await consumer.ensure_group()

    payload = json.dumps({
        "id": "twitter:abc:3",
        "source": "twitter",
        "channel": "search:$JUP",
        # Deliberately bland — VADER returns ~0 here.
        "body": "JUP exists.",
        "tickers_mentioned": ["JUP"],
        "created_at": "2026-05-28T14:22:00+00:00",
    })
    await redis_client.xadd("social:raw", {"data": payload})

    processed = await consumer.read_once()
    assert processed == 1  # ack'd, but no side effects

    state = await store.get_snapshot("JUP")
    assert state == {}
    assert await redis_client.xlen("social:scored") == 0
