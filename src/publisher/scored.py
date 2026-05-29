from __future__ import annotations

import logging

import redis.asyncio as redis

from src.models.scored import ScoredPost

logger = logging.getLogger("publisher.scored")


class ScoredPostPublisher:
    """
    Mirrors DecisionPublisher: writes each ScoredPost JSON to the
    `social:scored` stream, capped via approximate MAXLEN so the stream
    doesn't grow without bound. Phase 6 (backtest) and live debugging
    consume this — Phase 2 doesn't read it back, but emitting now keeps
    the cost low later.
    """

    STREAM_KEY = "social:scored"
    MAX_STREAM_LEN = 100_000

    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client

    async def publish(self, scored: ScoredPost) -> str:
        entry_id = await self.redis.xadd(
            self.STREAM_KEY,
            {"data": scored.to_json()},
            maxlen=self.MAX_STREAM_LEN,
            approximate=True,
        )
        result = entry_id.decode() if isinstance(entry_id, (bytes, bytearray)) else entry_id
        logger.debug(
            f"Published scored post {scored.post_id} sentiment={scored.sentiment:.3f} "
            f"tickers={scored.tickers} entry_id={result}"
        )
        return result
