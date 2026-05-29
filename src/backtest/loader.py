from __future__ import annotations

import heapq
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import AsyncIterator, Iterable


STREAMS = ("social:raw", "social:scored", "market:raw")


@dataclass(frozen=True)
class ReplayEvent:
    stream: str
    stream_id: str
    timestamp: datetime
    payload: bytes


class HistoricalReplayLoader:
    """Load historical Redis stream entries with XRANGE and merge by timestamp."""

    def __init__(self, redis_client, streams: Iterable[str] = STREAMS):
        self.redis = redis_client
        self.streams = tuple(streams)

    async def load(
        self,
        start_ts: datetime,
        end_ts: datetime,
        ticker_filter: set[str] | None = None,
    ) -> AsyncIterator[ReplayEvent]:
        start_ms = _to_ms(start_ts)
        end_ms = _to_ms(end_ts)
        heap: list[tuple[int, str, int, ReplayEvent]] = []
        seq = 0

        for stream in self.streams:
            entries = await self.redis.xrange(stream, min=f"{start_ms}-0", max=f"{end_ms}-999999")
            for raw_id, fields in entries:
                stream_id = _decode(raw_id)
                payload = _payload(fields)
                if payload is None:
                    continue
                event_ts = _event_timestamp(stream_id, payload)
                if not (start_ts <= event_ts <= end_ts):
                    continue
                if ticker_filter and not (_tickers(payload) & ticker_filter):
                    continue
                event = ReplayEvent(stream=stream, stream_id=stream_id, timestamp=event_ts, payload=payload)
                heapq.heappush(heap, (_to_ms(event_ts), stream, seq, event))
                seq += 1

        while heap:
            yield heapq.heappop(heap)[3]


def _payload(fields) -> bytes | None:
    data = fields.get(b"data") if isinstance(fields, dict) else None
    if data is None and isinstance(fields, dict):
        data = fields.get("data")
    if data is None:
        return None
    return data if isinstance(data, bytes) else str(data).encode()


def _event_timestamp(stream_id: str, payload: bytes) -> datetime:
    try:
        data = json.loads(payload.decode())
    except (ValueError, UnicodeDecodeError):
        data = {}
    for key in ("created_at", "scored_at", "collected_at"):
        if data.get(key):
            return _parse_ts(data[key])
    return datetime.fromtimestamp(int(stream_id.split("-", 1)[0]) / 1000, tz=timezone.utc)


def _tickers(payload: bytes) -> set[str]:
    try:
        data = json.loads(payload.decode())
    except (ValueError, UnicodeDecodeError):
        return set()
    values = data.get("tickers") or data.get("tickers_mentioned") or []
    return {str(t) for t in values}


def _parse_ts(value) -> datetime:
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _to_ms(ts: datetime) -> int:
    return int(_parse_ts(ts).timestamp() * 1000)


def _decode(value) -> str:
    return value.decode() if isinstance(value, (bytes, bytearray)) else str(value)


__all__ = ["HistoricalReplayLoader", "ReplayEvent", "STREAMS"]
