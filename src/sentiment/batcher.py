"""Micro-batching layer in front of FinBERT.

FinBERT inference is ~50ms/post on CPU. Run one post at a time and a busy
`social:raw` stream falls behind. This batcher accumulates texts and runs them
through the model in a single forward pass, flushing when either:

  - the batch reaches `batch_size`, or
  - `max_wait_seconds` elapses since the first queued item.

Callers `await submit(text)` and get back the `FinBertResult` for *their* text
once the batch their item landed in is flushed. Internally a single background
task drains a queue: it blocks for the first item (starting the batch clock),
then pulls more until the batch is full or the timer fires, runs the model in
a worker thread (so CPU inference never blocks the event loop), and resolves
each waiter's future.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
from typing import Callable

from src.sentiment.finbert import FinBertResult

logger = logging.getLogger("sentiment.batcher")


class FinBertBatcher:
    def __init__(
        self,
        score_batch: Callable[[list[str]], list[FinBertResult]],
        batch_size: int = 8,
        max_wait_seconds: float = 1.0,
    ):
        # `score_batch` is the (synchronous, CPU-bound) FinBertScorer.score_batch.
        self._score_batch = score_batch
        self._batch_size = max(1, batch_size)
        self._max_wait = max_wait_seconds
        self._queue: asyncio.Queue[tuple[str, asyncio.Future]] = asyncio.Queue()
        self._task: asyncio.Task | None = None
        self._executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="finbert-batcher"
        )
        self._closed = False
        # Observability: how many model forward-passes we've run.
        self.flush_count = 0

    async def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run(), name="finbert-batcher")

    async def stop(self) -> None:
        self._closed = True
        if self._task is not None:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        self._executor.shutdown(wait=True, cancel_futures=True)

    async def submit(self, text: str) -> FinBertResult:
        """Queue `text` for scoring and await its result."""
        loop = asyncio.get_event_loop()
        fut: asyncio.Future = loop.create_future()
        await self._queue.put((text, fut))
        return await fut

    async def _run(self) -> None:
        while True:
            # Block until the first item arrives — this starts the batch clock.
            text, fut = await self._queue.get()
            batch: list[tuple[str, asyncio.Future]] = [(text, fut)]
            deadline = asyncio.get_event_loop().time() + self._max_wait

            # Fill the batch until it's full or the wait window closes.
            while len(batch) < self._batch_size:
                remaining = deadline - asyncio.get_event_loop().time()
                if remaining <= 0:
                    break
                try:
                    item = await asyncio.wait_for(self._queue.get(), timeout=remaining)
                except asyncio.TimeoutError:
                    break
                batch.append(item)

            await self._flush(batch)

    async def _flush(self, batch: list[tuple[str, asyncio.Future]]) -> None:
        texts = [t for t, _ in batch]
        self.flush_count += 1
        try:
            # CPU-bound inference off the event loop.
            loop = asyncio.get_running_loop()
            results = await loop.run_in_executor(self._executor, self._score_batch, texts)
        except Exception as e:  # noqa: BLE001 — propagate to every waiter
            logger.error(f"FinBERT batch of {len(batch)} failed: {e}")
            for _, f in batch:
                if not f.done():
                    f.set_exception(e)
            return
        for (_, f), res in zip(batch, results):
            if not f.done():
                f.set_result(res)


__all__ = ["FinBertBatcher"]
