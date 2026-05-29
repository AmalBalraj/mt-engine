"""Manipulation detector tests — each heuristic, flag TTL, and the gate read."""

import asyncio

import pytest

from src.manipulation.config import ManipulationConfig
from src.manipulation.detector import (
    ManipulationDetector,
    normalize_text,
    text_signature,
)
from src.models.decision import Action
from src.scoring.risk_config import RiskConfig
from src.scoring.risk_gate import RiskSanityGate
from src.state.store import TickerStateStore

NOW_MS = 1_900_000_000_000  # fixed "now" for determinism


async def _seed(store, ticker, *, n, cred, source_fn, body_fn, base_ms=NOW_MS):
    """Record n mentions within the 5m window ending at base_ms."""
    for i in range(n):
        # Spread across the last 4 minutes so all land inside the 5m window.
        ts = base_ms - (i * 1000)
        await store.record_mention(
            ticker,
            post_id=f"{ticker}:{i}",
            source=source_fn(i),
            credibility=cred(i) if callable(cred) else cred,
            text_signature=text_signature(body_fn(i)),
            now_ms=ts,
        )


def _detector(store, tickers=("JUP",), **overrides):
    return ManipulationDetector(
        store=store,
        tickers=list(tickers),
        config=ManipulationConfig(**overrides),
    )


def test_normalize_text_order_and_punct_invariant():
    assert normalize_text("JUP to the MOON!!!") == normalize_text("moon, jup. to THE")
    assert text_signature("a b c") == text_signature("c b a")
    assert text_signature("a b c") != text_signature("a b d")


@pytest.mark.asyncio
async def test_new_account_burst_flags(redis_client):
    store = TickerStateStore(redis_client)
    # 12 low-credibility authors, distinct bodies, single source under monoculture
    # floor (<20) — so only the new-account heuristic can fire.
    await _seed(
        store, "JUP",
        n=12, cred=0.1,
        source_fn=lambda i: "twitter",
        body_fn=lambda i: f"unique post number {i} about jup today",
    )
    result = await _detector(store).evaluate("JUP", now_ms=NOW_MS)
    assert result.flagged
    assert "new_account_burst" in result.reasons
    flagged, reasons = await store.get_manipulation("JUP")
    assert flagged and "new_account_burst" in reasons


@pytest.mark.asyncio
async def test_text_similarity_cluster_flags(redis_client):
    store = TickerStateStore(redis_client)
    # 5 identical bodies, high credibility (no burst), count < 20 (no monoculture).
    await _seed(
        store, "JUP",
        n=5, cred=0.9,
        source_fn=lambda i: "twitter" if i % 2 else "telegram",
        body_fn=lambda i: "BUY JUP NOW best play of the year guaranteed gains",
    )
    result = await _detector(store).evaluate("JUP", now_ms=NOW_MS)
    assert result.flagged
    assert "text_similarity_cluster" in result.reasons
    assert "new_account_burst" not in result.reasons


@pytest.mark.asyncio
async def test_source_monoculture_flags(redis_client):
    store = TickerStateStore(redis_client)
    # 25 mentions, all telegram, high cred, distinct bodies.
    await _seed(
        store, "JUP",
        n=25, cred=0.9,
        source_fn=lambda i: "telegram",
        body_fn=lambda i: f"varied organic chatter number {i} about the token",
    )
    result = await _detector(store).evaluate("JUP", now_ms=NOW_MS)
    assert result.flagged
    assert "source_monoculture" in result.reasons


@pytest.mark.asyncio
async def test_mixed_organic_not_flagged(redis_client):
    store = TickerStateStore(redis_client)
    await _seed(
        store, "JUP",
        n=8, cred=0.7,
        source_fn=lambda i: ["twitter", "telegram", "reddit"][i % 3],
        body_fn=lambda i: f"genuinely different opinion {i} on where jup goes next",
    )
    result = await _detector(store).evaluate("JUP", now_ms=NOW_MS)
    assert not result.flagged
    assert result.reasons == []
    flagged, _ = await store.get_manipulation("JUP")
    assert not flagged


@pytest.mark.asyncio
async def test_old_mentions_fall_out_of_window(redis_client):
    store = TickerStateStore(redis_client)
    # 12 low-cred mentions but 6 minutes ago — outside the 5m window.
    await _seed(
        store, "JUP",
        n=12, cred=0.1,
        source_fn=lambda i: "twitter",
        body_fn=lambda i: f"old post {i}",
        base_ms=NOW_MS - 6 * 60 * 1000,
    )
    result = await _detector(store).evaluate("JUP", now_ms=NOW_MS)
    assert not result.flagged


@pytest.mark.asyncio
async def test_flag_has_ttl_and_expires(redis_client):
    store = TickerStateStore(redis_client)
    await store.set_manipulation_flag("JUP", ["new_account_burst"], ttl_seconds=1800)
    flagged, reasons = await store.get_manipulation("JUP")
    assert flagged and reasons == ["new_account_burst"]
    ttl = await redis_client.ttl(store.manipulation_key("JUP"))
    assert 0 < ttl <= 1800

    # Force near-immediate expiry to prove the flag clears on its own.
    await redis_client.pexpire(store.manipulation_key("JUP"), 10)
    await asyncio.sleep(0.05)
    flagged_after, _ = await store.get_manipulation("JUP")
    assert not flagged_after


@pytest.mark.asyncio
async def test_scan_all_emits_and_counts(redis_client):
    store = TickerStateStore(redis_client)
    await _seed(
        store, "JUP",
        n=25, cred=0.9,
        source_fn=lambda i: "telegram",
        body_fn=lambda i: f"chatter {i}",
    )
    detector = _detector(store, tickers=("JUP", "SOL"))
    flagged = await detector.scan_all(now_ms=NOW_MS)
    assert flagged == 1                       # only JUP fires
    assert (await store.get_manipulation("JUP"))[0]
    assert not (await store.get_manipulation("SOL"))[0]


@pytest.mark.asyncio
async def test_gate_forces_hold_when_flagged(redis_client):
    """Phase 4's gate reads the manipulation flag (injected as the loop does)
    and downgrades a BUY to HOLD with the manipulation reason."""
    store = TickerStateStore(redis_client)
    await store.set_manipulation_flag("JUP", ["source_monoculture"], ttl_seconds=1800)
    gate = RiskSanityGate(redis_client, store, RiskConfig())

    # Mirror the scoring loop: inject the flag + reasons into the state dict.
    flagged, reasons = await store.get_manipulation("JUP")
    state = {"liquidity_usd": "1000000"}      # healthy liquidity so only manip fires
    assert flagged
    import json as _json

    state["manipulation_flag"] = "true"
    state["manipulation_reasons"] = _json.dumps(reasons)

    result = await gate.evaluate("JUP", Action.BUY, state, now_ms=NOW_MS)
    assert result.action == Action.HOLD
    assert not result.risk_gate.passed
    assert "manipulation_flagged" in result.risk_gate.checks_failed
    # Counter incremented for observability.
    assert int(await redis_client.get("engine:gate:blocked:manipulation_flagged")) >= 1
