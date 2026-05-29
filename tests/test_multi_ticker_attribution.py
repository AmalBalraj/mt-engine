"""A social post that mentions [BTC, JUP] should update both ticker hashes."""
import json

import pytest

from src.consumers.base import StreamConsumer
from src.consumers.social import SocialMessageHandler
from src.health.heartbeat import HeartbeatEmitter
from src.publisher.scored import ScoredPostPublisher
from src.sentiment.vader import VaderScorer
from src.state.store import TickerStateStore


@pytest.mark.asyncio
async def test_multi_ticker_post_attributes_same_sentiment_to_each(redis_client):
    store = TickerStateStore(redis_client)
    consumer = StreamConsumer(
        redis_client=redis_client,
        stream_key="social:raw",
        group="sentiment-engine",
        consumer_name="test",
        component_name="social-consumer",
        handler=SocialMessageHandler(
            store=store,
            watchlist={"BTC", "JUP"},
            scorer=VaderScorer(),
            scored_publisher=ScoredPostPublisher(redis_client),
        ),
        heartbeat=HeartbeatEmitter(redis_client),
        block_ms=10,
    )
    await consumer.ensure_group()

    payload = json.dumps({
        "id": "twitter:abc:1",
        "source": "twitter",
        "channel": "search",
        "body": "Both BTC and JUP are looking great today, super bullish vibes!",
        "tickers_mentioned": ["BTC", "JUP"],
        "author": {"credibility": 0.7},
        "created_at": "2026-05-28T14:22:00+00:00",
    })
    await redis_client.xadd("social:raw", {"data": payload})
    assert await consumer.read_once() == 1

    btc_state = await store.get_snapshot("BTC")
    jup_state = await store.get_snapshot("JUP")

    assert int(btc_state["mention_count_5m"]) == 1
    assert int(jup_state["mention_count_5m"]) == 1
    # Same whole-post sentiment lands on both tickers (Phase 5 will do per-ticker).
    assert btc_state["sentiment_avg_5m"] == jup_state["sentiment_avg_5m"]
    assert float(btc_state["sentiment_avg_5m"]) > 0.3

    # The scored stream entry advertises both tickers.
    entries = await redis_client.xrange("social:scored")
    assert len(entries) == 1
    scored = json.loads(entries[0][1][b"data"])
    assert set(scored["tickers"]) == {"BTC", "JUP"}


@pytest.mark.asyncio
async def test_multi_ticker_filtered_to_watchlist_subset(redis_client):
    """An off-watchlist ticker in the post is silently dropped — but
    on-watchlist tickers still get the update."""
    store = TickerStateStore(redis_client)
    consumer = StreamConsumer(
        redis_client=redis_client,
        stream_key="social:raw",
        group="sentiment-engine",
        consumer_name="test",
        component_name="social-consumer",
        handler=SocialMessageHandler(
            store=store,
            watchlist={"BTC"},  # JUP not in watchlist
            scorer=VaderScorer(),
            scored_publisher=ScoredPostPublisher(redis_client),
        ),
        heartbeat=HeartbeatEmitter(redis_client),
        block_ms=10,
    )
    await consumer.ensure_group()

    payload = json.dumps({
        "id": "twitter:abc:2",
        "source": "twitter",
        "channel": "search",
        "body": "BTC and JUP both ripping, amazing news, very bullish!",
        "tickers_mentioned": ["BTC", "JUP"],
        "created_at": "2026-05-28T14:22:00+00:00",
    })
    await redis_client.xadd("social:raw", {"data": payload})
    assert await consumer.read_once() == 1

    btc = await store.get_snapshot("BTC")
    jup = await store.get_snapshot("JUP")
    assert int(btc["mention_count_5m"]) == 1
    assert jup == {}

    scored = json.loads((await redis_client.xrange("social:scored"))[0][1][b"data"])
    assert scored["tickers"] == ["BTC"]
