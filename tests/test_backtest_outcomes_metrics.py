from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from src.backtest.metrics import compute_metrics
from src.backtest.outcomes import DecisionOutcome, OutcomeCorrelator
from src.models.decision import Action, Decision, DecisionContext


def _decision(action: Action, ticker: str = "JUP", price: float = 100.0) -> Decision:
    return Decision(
        id=f"d:{ticker}:{action.value}",
        ticker=ticker,
        timestamp=datetime(2026, 5, 1, tzinfo=timezone.utc),
        action=action,
        confidence=1,
        composite_score=1,
        context=DecisionContext(latest_price_usd=price),
    )


@pytest.mark.asyncio
async def test_outcome_correlator_classifies_good_bad_stale(redis_client):
    base = datetime(2026, 5, 1, tzinfo=timezone.utc)
    for minutes, price in [(5, 101), (15, 101.5), (60, 102)]:
        ts_ms = int((base + timedelta(minutes=minutes)).timestamp() * 1000)
        await redis_client.xadd(
            "market:raw",
            {"data": f'{{"id":"m","tickers_mentioned":["JUP"],"raw_metadata":{{"price_usd":{price}}}}}'},
            id=f"{ts_ms}-0",
        )
    out = await OutcomeCorrelator(redis_client).correlate(_decision(Action.BUY))
    assert out.classification == "good"
    assert out.returns["1h"] == pytest.approx(0.02)

    await redis_client.flushall()
    for minutes, price in [(5, 100), (15, 100), (60, 98)]:
        ts_ms = int((base + timedelta(minutes=minutes)).timestamp() * 1000)
        await redis_client.xadd(
            "market:raw",
            {"data": f'{{"id":"m","tickers_mentioned":["JUP"],"raw_metadata":{{"price_usd":{price}}}}}'},
            id=f"{ts_ms}-0",
        )
    out = await OutcomeCorrelator(redis_client).correlate(_decision(Action.BUY))
    assert out.classification == "bad"

    await redis_client.flushall()
    out = await OutcomeCorrelator(redis_client).correlate(_decision(Action.BUY))
    assert out.classification == "stale"


def test_metrics_hit_rate_and_cumulative_return():
    decisions = [
        _decision(Action.BUY, ticker="JUP"),
        _decision(Action.SELL, ticker="SOL"),
        _decision(Action.HOLD, ticker="JUP"),
    ]
    outcomes = [
        DecisionOutcome(decisions[0].id, "JUP", "BUY", "good", 100, {"1h": 0.02}),
        DecisionOutcome(decisions[1].id, "SOL", "SELL", "bad", 100, {"1h": 0.02}),
        DecisionOutcome(decisions[2].id, "JUP", "HOLD", "hold", 100, {"1h": 0.0}),
    ]

    metrics = compute_metrics(decisions, outcomes, Counter({"liquidity_below_floor": 2}))

    assert metrics["decisions_by_action"]["BUY"] == 1
    assert metrics["decisions_by_action"]["HOLD"] == 1
    assert metrics["hit_rate"] == pytest.approx(0.5)
    assert metrics["hypothetical_cumulative_return"] == pytest.approx(0.0)
    assert metrics["risk_gate_blocked"] == {"liquidity_below_floor": 2}
