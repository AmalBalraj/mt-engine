"""Phase 4 — the real risk / sanity gate.

Every check is exercised against the gate's async `evaluate(ticker, action,
state, now_ms)` signature using a real `TickerStateStore` over fakeredis, so
the Redis-backed quota counter and market sorted set behave exactly as they
do in production. `now_ms` is pinned to a fixed UTC instant for determinism.
"""
from datetime import datetime, timezone

import pytest

from src.models.decision import Action
from src.models.inbound import InboundMarketSnapshot
from src.scoring.risk_config import RiskConfig
from src.scoring.risk_gate import RiskSanityGate
from src.state.store import TickerStateStore

# 2026-05-28T14:23:00Z — matches the id in ARCHITECTURE.md's output sample.
NOW_MS = 1_748_443_380_000
DAY = "2026-05-28"


def _gate(redis_client, **config_overrides):
    store = TickerStateStore(redis_client)
    config = RiskConfig(**config_overrides)
    return RiskSanityGate(redis_client, store, config), store


def _snap(price: float, liq: float = 100_000.0) -> InboundMarketSnapshot:
    return InboundMarketSnapshot(
        id="dexscreener:JUP:t",
        channel="JUPmint",
        tickers_mentioned=["JUP"],
        price_usd=price,
        volume_24h=1_000_000.0,
        liquidity_usd=liq,
        buy_sell_ratio=1.0,
        price_change_24h=0.0,
    )


# ----- liquidity floor -----


@pytest.mark.asyncio
async def test_liquidity_below_floor_forces_hold(redis_client):
    gate, _ = _gate(redis_client)
    res = await gate.evaluate("JUP", Action.BUY, {"liquidity_usd": "10000"}, now_ms=NOW_MS)
    assert res.action == Action.HOLD
    assert res.risk_gate.passed is False
    assert "liquidity_below_floor" in res.risk_gate.checks_failed


@pytest.mark.asyncio
async def test_liquidity_at_floor_passes(redis_client):
    gate, _ = _gate(redis_client)
    res = await gate.evaluate("JUP", Action.BUY, {"liquidity_usd": "50000"}, now_ms=NOW_MS)
    assert res.action == Action.BUY
    assert res.risk_gate.passed is True
    assert res.risk_gate.checks_failed == []


@pytest.mark.asyncio
async def test_liquidity_above_floor_passes(redis_client):
    gate, _ = _gate(redis_client)
    res = await gate.evaluate("JUP", Action.SELL, {"liquidity_usd": "250000"}, now_ms=NOW_MS)
    assert res.action == Action.SELL
    assert res.risk_gate.passed is True


# ----- cooldown -----


@pytest.mark.asyncio
async def test_cooldown_same_direction_within_window_blocked(redis_client):
    gate, _ = _gate(redis_client)
    state = {
        "liquidity_usd": "100000",
        "last_nonhold_action": "BUY",
        "last_nonhold_at_ms": str(NOW_MS - 5 * 60_000),  # 5 min ago; window 15
    }
    # STRONG_BUY is the same (buy) family as the prior BUY.
    res = await gate.evaluate("JUP", Action.STRONG_BUY, state, now_ms=NOW_MS)
    assert res.action == Action.HOLD
    assert "cooldown_active" in res.risk_gate.checks_failed


@pytest.mark.asyncio
async def test_cooldown_opposite_direction_passes(redis_client):
    gate, _ = _gate(redis_client)
    state = {
        "liquidity_usd": "100000",
        "last_nonhold_action": "BUY",
        "last_nonhold_at_ms": str(NOW_MS - 5 * 60_000),
    }
    res = await gate.evaluate("JUP", Action.SELL, state, now_ms=NOW_MS)
    assert res.action == Action.SELL
    assert res.risk_gate.passed is True


@pytest.mark.asyncio
async def test_cooldown_expired_passes(redis_client):
    gate, _ = _gate(redis_client)
    state = {
        "liquidity_usd": "100000",
        "last_nonhold_action": "BUY",
        "last_nonhold_at_ms": str(NOW_MS - 20 * 60_000),  # 20 min ago > 15
    }
    res = await gate.evaluate("JUP", Action.BUY, state, now_ms=NOW_MS)
    assert res.action == Action.BUY


# ----- daily quota -----


@pytest.mark.asyncio
async def test_daily_quota_blocks_after_max(redis_client):
    gate, _ = _gate(redis_client)
    state = {"liquidity_usd": "100000"}
    for _ in range(20):  # the day's budget
        res = await gate.evaluate("JUP", Action.BUY, state, now_ms=NOW_MS)
        assert res.action == Action.BUY
    res = await gate.evaluate("JUP", Action.BUY, state, now_ms=NOW_MS)  # 21st
    assert res.action == Action.HOLD
    assert "daily_quota_exceeded" in res.risk_gate.checks_failed


@pytest.mark.asyncio
async def test_holds_do_not_consume_quota(redis_client):
    gate, _ = _gate(redis_client)
    state = {"liquidity_usd": "100000"}
    for _ in range(30):
        await gate.evaluate("JUP", Action.HOLD, state, now_ms=NOW_MS)
    # The counter was never created — HOLDs never touch the quota.
    assert await redis_client.get(f"engine:quota:JUP:{DAY}") is None
    res = await gate.evaluate("JUP", Action.BUY, state, now_ms=NOW_MS)
    assert res.action == Action.BUY


@pytest.mark.asyncio
async def test_blocked_decision_does_not_consume_quota(redis_client):
    gate, _ = _gate(redis_client)
    # Liquidity blocks every attempt, so the quota counter must stay untouched.
    for _ in range(25):
        await gate.evaluate("JUP", Action.BUY, {"liquidity_usd": "1000"}, now_ms=NOW_MS)
    assert await redis_client.get(f"engine:quota:JUP:{DAY}") is None


@pytest.mark.asyncio
async def test_quota_counter_rolls_over_at_utc_midnight(redis_client):
    gate, _ = _gate(redis_client)
    state = {"liquidity_usd": "100000"}
    day1 = int(datetime(2026, 5, 28, 23, 59, tzinfo=timezone.utc).timestamp() * 1000)
    for _ in range(20):
        await gate.evaluate("JUP", Action.BUY, state, now_ms=day1)
    over = await gate.evaluate("JUP", Action.BUY, state, now_ms=day1)
    assert over.action == Action.HOLD  # day1 budget spent
    # One minute later, but the next UTC day — fresh counter.
    day2 = int(datetime(2026, 5, 29, 0, 1, tzinfo=timezone.utc).timestamp() * 1000)
    res = await gate.evaluate("JUP", Action.BUY, state, now_ms=day2)
    assert res.action == Action.BUY


# ----- price-gap sanity -----


@pytest.mark.asyncio
async def test_price_gap_large_and_fast_forces_hold(redis_client):
    gate, store = _gate(redis_client)
    await store.record_market_snapshot("JUP", _snap(1.00), now_ms=NOW_MS - 30_000)
    await store.record_market_snapshot("JUP", _snap(1.20), now_ms=NOW_MS)  # +20% in 30s
    res = await gate.evaluate("JUP", Action.BUY, {"liquidity_usd": "100000"}, now_ms=NOW_MS)
    assert res.action == Action.HOLD
    assert "price_gap_exceeded" in res.risk_gate.checks_failed


@pytest.mark.asyncio
async def test_price_gap_large_but_slow_passes(redis_client):
    gate, store = _gate(redis_client)
    await store.record_market_snapshot("JUP", _snap(1.00), now_ms=NOW_MS - 120_000)  # 120s
    await store.record_market_snapshot("JUP", _snap(1.20), now_ms=NOW_MS)
    res = await gate.evaluate("JUP", Action.BUY, {"liquidity_usd": "100000"}, now_ms=NOW_MS)
    assert res.action == Action.BUY  # >60s apart → not bad data


@pytest.mark.asyncio
async def test_price_gap_small_passes(redis_client):
    gate, store = _gate(redis_client)
    await store.record_market_snapshot("JUP", _snap(1.00), now_ms=NOW_MS - 30_000)
    await store.record_market_snapshot("JUP", _snap(1.05), now_ms=NOW_MS)  # +5%
    res = await gate.evaluate("JUP", Action.BUY, {"liquidity_usd": "100000"}, now_ms=NOW_MS)
    assert res.action == Action.BUY


# ----- manipulation flag -----


@pytest.mark.asyncio
async def test_manipulation_flag_true_forces_hold(redis_client):
    gate, _ = _gate(redis_client)
    state = {"liquidity_usd": "100000", "manipulation_flag": "true"}
    res = await gate.evaluate("JUP", Action.BUY, state, now_ms=NOW_MS)
    assert res.action == Action.HOLD
    assert "manipulation_flagged" in res.risk_gate.checks_failed


@pytest.mark.asyncio
async def test_manipulation_flag_false_passes(redis_client):
    gate, _ = _gate(redis_client)
    state = {"liquidity_usd": "100000", "manipulation_flag": "false"}
    res = await gate.evaluate("JUP", Action.BUY, state, now_ms=NOW_MS)
    assert res.action == Action.BUY


# ----- risk_gate field population -----


@pytest.mark.asyncio
async def test_risk_gate_hold_passthrough(redis_client):
    gate, _ = _gate(redis_client)
    res = await gate.evaluate("JUP", Action.HOLD, {"liquidity_usd": "100000"}, now_ms=NOW_MS)
    assert res.risk_gate.passed is True
    assert res.risk_gate.checks_failed == []
    assert res.risk_gate.checks_run  # the full check list is always surfaced


@pytest.mark.asyncio
async def test_risk_gate_clean_buy_passed_true(redis_client):
    gate, _ = _gate(redis_client)
    res = await gate.evaluate("JUP", Action.BUY, {"liquidity_usd": "100000"}, now_ms=NOW_MS)
    assert res.action == Action.BUY
    assert res.risk_gate.passed is True
    assert res.risk_gate.checks_failed == []


@pytest.mark.asyncio
async def test_risk_gate_downgrade_records_all_reasons(redis_client):
    gate, _ = _gate(redis_client)
    state = {"liquidity_usd": "1000", "manipulation_flag": "true"}
    res = await gate.evaluate("JUP", Action.BUY, state, now_ms=NOW_MS)
    assert res.risk_gate.passed is False
    assert "liquidity_below_floor" in res.risk_gate.checks_failed
    assert "manipulation_flagged" in res.risk_gate.checks_failed


# ----- observability counters -----


@pytest.mark.asyncio
async def test_blocked_reason_counter_increments(redis_client):
    gate, _ = _gate(redis_client)
    state = {"liquidity_usd": "1000"}
    await gate.evaluate("JUP", Action.BUY, state, now_ms=NOW_MS)
    assert int(await redis_client.get("engine:gate:blocked:liquidity_below_floor")) == 1
    await gate.evaluate("JUP", Action.BUY, state, now_ms=NOW_MS)
    assert int(await redis_client.get("engine:gate:blocked:liquidity_below_floor")) == 2


# ----- duplicate-HOLD suppression (Phase 1 behaviour preserved) -----


@pytest.mark.asyncio
async def test_first_hold_is_published(redis_client):
    gate, _ = _gate(redis_client)
    res = await gate.evaluate("JUP", Action.HOLD, {"liquidity_usd": "100000"}, now_ms=NOW_MS)
    assert res.publish is True


@pytest.mark.asyncio
async def test_duplicate_consecutive_hold_is_suppressed(redis_client):
    gate, _ = _gate(redis_client)
    state = {"liquidity_usd": "100000", "last_decision": "HOLD"}
    res = await gate.evaluate("JUP", Action.HOLD, state, now_ms=NOW_MS)
    assert res.publish is False
