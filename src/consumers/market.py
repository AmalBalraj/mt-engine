from __future__ import annotations

import logging

from src.models.inbound import InboundMarketSnapshot
from src.state.store import TickerStateStore

logger = logging.getLogger("consumer.market")


class MarketMessageHandler:
    """Updates per-ticker state with the latest market snapshot fields."""

    def __init__(self, store: TickerStateStore, watchlist: set[str]):
        self.store = store
        self.watchlist = watchlist

    async def __call__(self, payload: bytes) -> None:
        snap = InboundMarketSnapshot.from_json(payload)
        tickers = [t for t in snap.tickers_mentioned if t in self.watchlist]
        if not tickers:
            return
        for ticker in tickers:
            await self.store.record_market_snapshot(ticker, snap)
        logger.debug(
            f"market snap id={snap.id} tickers={tickers} price={snap.price_usd}"
        )
