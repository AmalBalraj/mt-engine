from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import timedelta

from src.models.decision import Action, Decision


HORIZONS = {
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
}
STALE_TOLERANCE_SECONDS = 120


@dataclass(frozen=True)
class DecisionOutcome:
    decision_id: str
    ticker: str
    action: str
    classification: str
    entry_price: float | None
    returns: dict[str, float | None]


class OutcomeCorrelator:
    def __init__(self, redis_client):
        self.redis = redis_client

    async def correlate(self, decision: Decision) -> DecisionOutcome:
        ticker = decision.ticker
        entry = decision.context.latest_price_usd
        if entry is None:
            entry = await self._price_near(ticker, decision.timestamp)
        returns: dict[str, float | None] = {}
        stale = False
        for label, delta in HORIZONS.items():
            price = await self._price_near(ticker, decision.timestamp + delta)
            if price is None or entry in (None, 0):
                returns[label] = None
                stale = True
            else:
                returns[label] = (price - entry) / entry

        classification = _classify(decision.action, returns.get("1h"), stale)
        return DecisionOutcome(
            decision_id=decision.id,
            ticker=ticker,
            action=decision.action.value,
            classification=classification,
            entry_price=entry,
            returns=returns,
        )

    async def _price_near(self, ticker: str, target_ts) -> float | None:
        target_ms = int(target_ts.timestamp() * 1000)
        min_id = f"{target_ms - STALE_TOLERANCE_SECONDS * 1000}-0"
        max_id = f"{target_ms + STALE_TOLERANCE_SECONDS * 1000}-999999"
        entries = await self.redis.xrange("market:raw", min=min_id, max=max_id)
        best: tuple[int, float] | None = None
        for raw_id, fields in entries:
            payload = fields.get(b"data") or fields.get("data")
            if payload is None:
                continue
            data = json.loads(payload.decode() if isinstance(payload, bytes) else payload)
            tickers = set(data.get("tickers_mentioned") or [])
            if ticker not in tickers:
                continue
            price = _price(data)
            if price is None:
                continue
            stream_ms = int((_decode(raw_id)).split("-", 1)[0])
            distance = abs(stream_ms - target_ms)
            if best is None or distance < best[0]:
                best = (distance, price)
        return None if best is None else best[1]


def _classify(action: Action, ret_1h: float | None, stale: bool) -> str:
    if action == Action.HOLD:
        return "hold"
    if stale or ret_1h is None:
        return "stale"
    if action in (Action.BUY, Action.STRONG_BUY):
        if ret_1h >= 0.01:
            return "good"
        if ret_1h <= -0.01:
            return "bad"
    if action in (Action.SELL, Action.STRONG_SELL):
        if ret_1h <= -0.01:
            return "good"
        if ret_1h >= 0.01:
            return "bad"
    return "neutral"


def _price(data: dict) -> float | None:
    raw = (data.get("raw_metadata") or {}).get("price_usd")
    try:
        return None if raw is None else float(raw)
    except (TypeError, ValueError):
        return None


def _decode(value) -> str:
    return value.decode() if isinstance(value, (bytes, bytearray)) else str(value)


__all__ = ["DecisionOutcome", "OutcomeCorrelator", "HORIZONS"]
