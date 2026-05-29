from __future__ import annotations

import logging

import redis.asyncio as redis

from src.models.decision import Decision

logger = logging.getLogger("publisher")


class DecisionPublisher:
    STREAM_KEY = "decisions:raw"
    MAX_STREAM_LEN = 100_000

    def __init__(self, redis_client: redis.Redis):
        self.redis = redis_client

    async def publish(self, decision: Decision) -> str:
        entry_id = await self.redis.xadd(
            self.STREAM_KEY,
            {"data": decision.to_json()},
            maxlen=self.MAX_STREAM_LEN,
            approximate=True,
        )
        result = entry_id.decode() if isinstance(entry_id, (bytes, bytearray)) else entry_id
        logger.info(
            f"Published decision {decision.ticker} action={decision.action.value} "
            f"score={decision.composite_score:.3f} entry_id={result}"
        )
        return result
