import json
from datetime import datetime, timezone

import pytest

from src.backtest.loader import HistoricalReplayLoader


def _ts(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(timezone.utc)


@pytest.mark.asyncio
async def test_loader_emits_events_in_timestamp_order(redis_client):
    await redis_client.xadd("market:raw", {"data": json.dumps({"id": "m1", "tickers_mentioned": ["JUP"], "created_at": "2026-05-01T00:00:03Z"})}, id="1777593603000-0")
    await redis_client.xadd("social:raw", {"data": json.dumps({"id": "s1", "source": "twitter", "tickers_mentioned": ["JUP"], "created_at": "2026-05-01T00:00:01Z"})}, id="1777593601000-0")
    await redis_client.xadd("social:scored", {"data": json.dumps({"post_id": "p1", "tickers": ["JUP"], "created_at": "2026-05-01T00:00:02Z"})}, id="1777593602000-0")

    events = [
        e async for e in HistoricalReplayLoader(redis_client).load(
            _ts("2026-05-01T00:00:00Z"), _ts("2026-05-01T00:00:10Z")
        )
    ]

    assert [e.stream for e in events] == ["social:raw", "social:scored", "market:raw"]
    assert [e.timestamp.isoformat() for e in events] == [
        "2026-05-01T00:00:01+00:00",
        "2026-05-01T00:00:02+00:00",
        "2026-05-01T00:00:03+00:00",
    ]


@pytest.mark.asyncio
async def test_loader_respects_ticker_filter(redis_client):
    await redis_client.xadd("social:scored", {"data": json.dumps({"post_id": "j", "tickers": ["JUP"], "created_at": "2026-05-01T00:00:01Z"})}, id="1777593601000-0")
    await redis_client.xadd("social:scored", {"data": json.dumps({"post_id": "s", "tickers": ["SOL"], "created_at": "2026-05-01T00:00:02Z"})}, id="1777593602000-0")

    events = [
        e async for e in HistoricalReplayLoader(redis_client).load(
            _ts("2026-05-01T00:00:00Z"),
            _ts("2026-05-01T00:00:10Z"),
            ticker_filter={"SOL"},
        )
    ]

    assert len(events) == 1
    assert json.loads(events[0].payload)["post_id"] == "s"
