import json
from datetime import datetime, timezone

import pytest

from src.models.decision import (
    Action,
    Decision,
    DecisionContext,
    RiskGate,
    ScoreComponents,
)
from src.publisher.publisher import DecisionPublisher


def _make_decision() -> Decision:
    return Decision(
        id="decision:JUP:1748443380000",
        ticker="JUP",
        timestamp=datetime(2026, 5, 28, 14, 23, 0, tzinfo=timezone.utc),
        action=Action.HOLD,
        confidence=0.0,
        composite_score=0.0,
        components=ScoreComponents(),
        context=DecisionContext(
            social_post_count_15m=3,
            avg_sentiment_15m=0.0,
            latest_price_usd=0.89,
            liquidity_usd=2_400_000.0,
            volume_24h=8_500_000.0,
            source_breakdown={"twitter": 2, "telegram": 1, "reddit": 0},
        ),
        reasons=[],
        risk_gate=RiskGate(passed=True, checks_run=["duplicate_hold_ok"]),
    )


@pytest.mark.asyncio
async def test_publisher_emits_well_formed_decision(redis_client):
    publisher = DecisionPublisher(redis_client)
    entry_id = await publisher.publish(_make_decision())

    assert entry_id
    length = await redis_client.xlen("decisions:raw")
    assert length == 1

    entries = await redis_client.xrange("decisions:raw")
    assert len(entries) == 1
    _id, fields = entries[0]
    payload = json.loads(fields[b"data"])

    # Schema sanity per ARCHITECTURE.md "Output"
    assert payload["id"] == "decision:JUP:1748443380000"
    assert payload["ticker"] == "JUP"
    assert payload["action"] == "HOLD"
    assert payload["composite_score"] == 0.0
    assert payload["confidence"] == 0.0
    assert set(payload["components"].keys()) == {
        "sentiment_signal",
        "velocity_signal",
        "price_momentum_signal",
        "confluence_bonus",
        "manipulation_penalty",
        "raw_score_before_clip",
    }
    assert payload["context"]["latest_price_usd"] == 0.89
    assert payload["context"]["source_breakdown"]["twitter"] == 2
    assert payload["risk_gate"]["passed"] is True
    assert "duplicate_hold_ok" in payload["risk_gate"]["checks_run"]
    assert payload["timestamp"].startswith("2026-05-28T14:23:00")
