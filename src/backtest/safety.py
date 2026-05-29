from __future__ import annotations


LIVE_STATE_PREFIX = "engine:state:"
BACKTEST_PREFIX = "engine:backtest:"
DECISIONS_STREAM = "decisions:raw"


def assert_backtest_key(key: str) -> None:
    if key.startswith(LIVE_STATE_PREFIX):
        raise RuntimeError(f"backtest attempted to touch live state key {key!r}")


def assert_not_decisions_raw(stream: str) -> None:
    if stream == DECISIONS_STREAM:
        raise RuntimeError("backtest mode must not publish to decisions:raw")


class BacktestDecisionSink:
    async def publish(self, decision) -> None:
        raise RuntimeError("backtest decisions must be captured in memory, not published")


__all__ = ["assert_backtest_key", "assert_not_decisions_raw", "BacktestDecisionSink"]
