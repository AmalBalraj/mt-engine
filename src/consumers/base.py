from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable

import redis.asyncio as redis

from src.health.heartbeat import HeartbeatEmitter

logger = logging.getLogger("consumer")

# Stream entries are `xadd`'d with the single field `data` whose value is a JSON string.
PAYLOAD_FIELD = b"data"


class StreamConsumer:
    """
    Generic XREADGROUP loop. One per stream. Joins the engine's consumer group,
    blocks for messages, hands each off to a handler, acks on success.
    """

    def __init__(
        self,
        redis_client: redis.Redis,
        stream_key: str,
        group: str,
        consumer_name: str,
        component_name: str,
        handler: Callable[[bytes], Awaitable[None]],
        heartbeat: HeartbeatEmitter,
        heartbeat_interval: int = 15,
        block_ms: int = 1000,
        batch_size: int = 100,
        concurrent: bool = False,
    ):
        self.redis = redis_client
        self.stream_key = stream_key
        self.group = group
        self.consumer_name = consumer_name
        self.component_name = component_name
        self.handler = handler
        self.heartbeat = heartbeat
        self.heartbeat_interval = heartbeat_interval
        self.block_ms = block_ms
        self.batch_size = batch_size
        # When True, all entries from one XREADGROUP batch are dispatched to
        # the handler concurrently (asyncio.gather) rather than one-at-a-time.
        # The social consumer sets this so multiple posts land in the FinBERT
        # batcher together and get scored in a single forward pass. Each entry
        # is still ACK'd individually on its own success.
        self.concurrent = concurrent

    async def ensure_group(self) -> None:
        try:
            await self.redis.xgroup_create(self.stream_key, self.group, id="0", mkstream=True)
            logger.info(f"Created consumer group {self.group} on {self.stream_key}")
        except redis.ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise

    async def read_once(self) -> int:
        """Read one batch from the stream, hand each entry to the handler, ack on success.

        Returns the count of successfully processed entries. Exposed for tests.
        """
        try:
            resp = await self.redis.xreadgroup(
                groupname=self.group,
                consumername=self.consumer_name,
                streams={self.stream_key: ">"},
                count=self.batch_size,
                block=self.block_ms,
            )
        except asyncio.CancelledError:
            raise
        except Exception as e:
            logger.error(f"{self.component_name} xreadgroup failed: {e}")
            return 0

        if not resp:
            return 0

        entries = [(eid, fields) for _stream, batch in resp for eid, fields in batch]
        if self.concurrent:
            results = await asyncio.gather(
                *(self._process_entry(eid, fields) for eid, fields in entries)
            )
            return sum(results)

        processed = 0
        for entry_id, fields in entries:
            processed += await self._process_entry(entry_id, fields)
        return processed

    async def _process_entry(self, entry_id, fields) -> int:
        """Hand one entry to the handler and ACK on success. Returns 1 if the
        entry was processed (or skipped as malformed), 0 if the handler raised
        (left un-ACK'd so a future reaper can reclaim it via XPENDING)."""
        payload = fields.get(PAYLOAD_FIELD)
        if payload is None:
            await self.redis.xack(self.stream_key, self.group, entry_id)
            return 0
        try:
            await self.handler(payload)
            await self.redis.xack(self.stream_key, self.group, entry_id)
            return 1
        except Exception as e:
            logger.error(
                f"{self.component_name} handler failed for {entry_id!r}: {e}"
            )
            return 0

    async def start(self) -> None:
        await self.ensure_group()
        await self.heartbeat.emit(self.component_name, status="running")
        last_beat = asyncio.get_event_loop().time()
        total_processed = 0

        while True:
            processed = await self.read_once()
            total_processed += processed
            if processed == 0:
                # Some client backends (notably fakeredis) ignore BLOCK and return
                # immediately on an empty stream. Yield so we stay cancellable
                # and don't spin at 100% CPU when there's nothing to do.
                await asyncio.sleep(0)

            now = asyncio.get_event_loop().time()
            if now - last_beat >= self.heartbeat_interval:
                await self.heartbeat.emit(
                    self.component_name,
                    status="running",
                    details={"processed": total_processed, "stream": self.stream_key},
                )
                last_beat = now
