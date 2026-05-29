"""Phase 3 — end-to-end ScoringLoop tick produces a fully populated decision."""
import json

import pytest

from src.health.heartbeat import HeartbeatEmitter
from src.models.inbound import InboundMarketSnapshot
from src.publisher.publisher import DecisionPublisher
from src.scoring.loop import ScoringLoop
from src.scoring.risk_config import RiskConfig
from src.scoring.risk_gate import RiskSanityGate
from src.scoring.scorer import CompositeScorer
from src.scoring.weights import ScoringWeights
from src.state.store import TickerStateStore


def _market_snap(price: float, vol: float, liq: float, ratio: float) -> InboundMarketSnapshot:
    return InboundMarketSnapshot(
        id="dexscreener:JUP:test",
        channel="JUPmint",
        tickers_mentioned=["JUP"],
        price_usd=price,
        volume_24h=vol,
        liquidity_usd=liq,
        buy_sell_ratio=ratio,
        price_change_24h=0.0,
    )


@pytest.mark.asyncio
async def test_scoring_loop_emits_fully_populated_decision(redis_client):
    store = TickerStateStore(redis_client)
    # The loop's first action each tick is refresh_*(), which recomputes the
    # hash from the underlying sorted sets — so we have to seed the *sorted
    # sets*, not just the hash, or the seeded values get blown away.
    import time as _time
    now_ms = int(_time.time() * 1000)

    # Sentiment: 12 strongly-positive twitter + telegram posts within 5m so
    # avg ≈ 0.7, plus older posts to push 1h count to 48 (baseline 4).
    twitter_posts = 8
    telegram_posts = 4
    for i in range(twitter_posts):
        await store.record_sentiment(
            "JUP", sentiment=0.7, weight=1.0,
            post_id=f"tw:{i}", source="twitter", now_ms=now_ms - i * 1000,
        )
    for i in range(telegram_posts):
        await store.record_sentiment(
            "JUP", sentiment=0.6, weight=1.0,
            post_id=f"tg:{i}", source="telegram", now_ms=now_ms - i * 1000,
        )
    # Push 1h count to 48 by injecting older entries.
    for i in range(48 - 12):
        await store.record_sentiment(
            "JUP", sentiment=0.4, weight=1.0,
            post_id=f"older:{i}",
            # Inside 1h but outside 5m so they bump the 1h baseline only.
            now_ms=now_ms - (10 + i) * 60_000,
        )

    # Market history so price_change_5m resolves to a real float.
    await store.record_market_snapshot(
        "JUP",
        _market_snap(price=1.4, vol=900_000, liq=500_000, ratio=1.1),
        now_ms=now_ms - 6 * 60_000,
    )
    await store.record_market_snapshot(
        "JUP",
        _market_snap(price=1.5, vol=1_000_000, liq=500_000, ratio=1.2),
        now_ms=now_ms,
    )

    loop = ScoringLoop(
        store=store,
        scorer=CompositeScorer(ScoringWeights()),
        gate=RiskSanityGate(redis_client, store, RiskConfig()),
        publisher=DecisionPublisher(redis_client),
        heartbeat=HeartbeatEmitter(redis_client),
        tickers=["JUP"],
        interval_seconds=60,
    )
    await loop._tick()

    # Decision was published.
    entries = await redis_client.xrange("decisions:raw")
    assert len(entries) == 1
    _id, fields = entries[0]
    payload = json.loads(fields[b"data"])

    # Shape: components, context, reasons all populated.
    comps = payload["components"]
    assert comps["sentiment_signal"] != 0.0
    assert comps["velocity_signal"] != 0.0
    assert "raw_score_before_clip" in comps
    assert comps["manipulation_penalty"] == 0.0

    ctx = payload["context"]
    assert ctx["latest_price_usd"] == 1.50
    assert ctx["liquidity_usd"] == 500000.0
    assert ctx["mention_count_5m"] == 12
    assert ctx["source_breakdown"]["twitter"] == 8
    assert ctx["source_breakdown"]["telegram"] == 4
    assert ctx["source_breakdown"]["reddit"] == 0
    # price_change_5m should be a real float now that we have two market entries.
    # (Old snapshot at t-300s, latest at t-0; not enough gap for a clean
    # anchor but compute_market_windows still produces a value.)
    assert ctx["price_change_5m"] is not None

    assert isinstance(payload["reasons"], list)
    # Strong signals should generate at least one tag.
    assert payload["reasons"], "expected non-empty reasons for a strong signal"

    # velocity_zscore persisted into state.
    state = await store.get_snapshot("JUP")
    assert "velocity_zscore" in state
    assert float(state["velocity_zscore"]) > 0


@pytest.mark.asyncio
async def test_scoring_loop_components_sum_to_score(redis_client):
    """Sanity: w-weighted components should add up to the reported composite_score."""
    store = TickerStateStore(redis_client)

    import time as _time
    now_ms = int(_time.time() * 1000)

    # 8 posts within 5m (also count for 15m, 1h) + 16 older within 1h.
    for i in range(8):
        await store.record_sentiment(
            "JUP", sentiment=0.5, weight=1.0,
            post_id=f"recent:{i}", source="twitter", now_ms=now_ms - i * 1000,
        )
    for i in range(16):
        await store.record_sentiment(
            "JUP", sentiment=0.5, weight=1.0,
            post_id=f"older:{i}", now_ms=now_ms - (15 + i) * 60_000,
        )

    weights = ScoringWeights()
    loop = ScoringLoop(
        store=store,
        scorer=CompositeScorer(weights),
        gate=RiskSanityGate(redis_client, store, RiskConfig()),
        publisher=DecisionPublisher(redis_client),
        heartbeat=HeartbeatEmitter(redis_client),
        tickers=["JUP"],
        interval_seconds=60,
    )
    await loop._tick()

    payload = json.loads((await redis_client.xrange("decisions:raw"))[0][1][b"data"])
    comps = payload["components"]
    score = payload["composite_score"]

    reconstructed = (
        weights.w1_sentiment * comps["sentiment_signal"]
        + weights.w2_velocity * comps["velocity_signal"]
        + weights.w3_price_momentum * comps["price_momentum_signal"]
        + weights.w4_confluence * comps["confluence_bonus"]
        - weights.w5_manipulation * comps["manipulation_penalty"]
    )
    # After-clip composite should match the unclipped recomposition (no clip fired here).
    assert reconstructed == pytest.approx(score, abs=1e-6)
    assert comps["raw_score_before_clip"] == pytest.approx(reconstructed, abs=1e-6)
