"""FinBERT micro-batcher tests — batch-full and timer-flush paths."""

import asyncio

import pytest

from src.sentiment.batcher import FinBertBatcher
from src.sentiment.finbert import FinBertResult


class _SpyScorer:
    """Records each batch's size; returns one result per input text."""

    def __init__(self):
        self.batch_sizes: list[int] = []

    def score_batch(self, texts):
        self.batch_sizes.append(len(texts))
        return [FinBertResult(sentiment=0.5, confidence=0.9, probabilities={}) for _ in texts]


@pytest.mark.asyncio
async def test_full_batch_flushes_once():
    spy = _SpyScorer()
    # Large wait so only the size trigger can fire.
    batcher = FinBertBatcher(spy.score_batch, batch_size=8, max_wait_seconds=5.0)
    await batcher.start()
    try:
        results = await asyncio.gather(*(batcher.submit(f"post {i}") for i in range(8)))
    finally:
        await batcher.stop()

    assert len(results) == 8
    assert all(r.sentiment == 0.5 for r in results)
    assert spy.batch_sizes == [8]      # exactly one forward pass
    assert batcher.flush_count == 1


@pytest.mark.asyncio
async def test_partial_batch_flushes_on_timer():
    spy = _SpyScorer()
    # Short wait so 3 posts (< batch_size) flush when the timer fires.
    batcher = FinBertBatcher(spy.score_batch, batch_size=8, max_wait_seconds=0.1)
    await batcher.start()
    try:
        results = await asyncio.gather(*(batcher.submit(f"post {i}") for i in range(3)))
    finally:
        await batcher.stop()

    assert len(results) == 3
    assert spy.batch_sizes == [3]      # one batch of 3, flushed by the timer
    assert batcher.flush_count == 1


@pytest.mark.asyncio
async def test_batch_failure_propagates_to_waiters():
    class _Boom:
        def score_batch(self, texts):
            raise RuntimeError("model exploded")

    batcher = FinBertBatcher(_Boom().score_batch, batch_size=2, max_wait_seconds=0.1)
    await batcher.start()
    try:
        with pytest.raises(RuntimeError, match="model exploded"):
            await batcher.submit("x")
    finally:
        await batcher.stop()
