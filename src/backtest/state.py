from __future__ import annotations

from src.state.store import TickerStateStore


class BacktestStateStore(TickerStateStore):
    """Ticker state store isolated from the live engine namespace."""

    KEY_PREFIX = "engine:backtest:state"
    SENTIMENT_PREFIX = "engine:backtest:state:sentiment"
    MARKET_PREFIX = "engine:backtest:state:market"
    MENTIONS_PREFIX = "engine:backtest:state:mentions"
    MANIPULATION_PREFIX = "engine:backtest:state:manipulation"


__all__ = ["BacktestStateStore"]
