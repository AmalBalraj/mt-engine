import json

import pytest

from src.consumers.base import StreamConsumer
from src.consumers.market import MarketMessageHandler
from src.health.heartbeat import HeartbeatEmitter
from src.state.store import TickerStateStore


@pytest.mark.asyncio
async def test_market_consumer_records_snapshot(redis_client):
    store = TickerStateStore(redis_client)
    consumer = StreamConsumer(
        redis_client=redis_client,
        stream_key="market:raw",
        group="sentiment-engine",
        consumer_name="test",
        component_name="market-consumer",
        handler=MarketMessageHandler(store, watchlist={"JUP"}),
        heartbeat=HeartbeatEmitter(redis_client),
        block_ms=10,
    )
    await consumer.ensure_group()

    payload = json.dumps({
        "id": "dexscreener:JUP:1",
        "source": "dexscreener",
        "channel": "JUPmint",
        "tickers_mentioned": ["JUP"],
        "raw_metadata": {
            "price_usd": 0.89,
            "volume_24h": 8_500_000,
            "liquidity_usd": 2_400_000,
            "buy_sell_ratio": 1.26,
            "price_change_24h": 0.041,
        },
        "created_at": "2026-05-28T14:22:00+00:00",
    })
    await redis_client.xadd("market:raw", {"data": payload})

    processed = await consumer.read_once()
    assert processed == 1

    state = await store.get_snapshot("JUP")
    assert state["latest_price_usd"] == "0.89"
    assert state["volume_24h"] == "8500000.0"
    assert state["liquidity_usd"] == "2400000.0"
    assert state["buy_sell_ratio"] == "1.26"
    assert "market_updated_at" in state
