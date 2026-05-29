"""Risk / sanity gate (Phase 4).

The final filter before a decision is published. Turns the noisy stream
of BUY/SELL decisions the composite scorer emits into something
defensible by enforcing the checks from ARCHITECTURE.md's "Risk / sanity
gate" section:

1. Liquidity floor       — < MIN_LIQUIDITY_USD            → force HOLD
2. Manipulation flag     — engine:state hash flag set     → force HOLD
3. Price-gap sanity      — > MAX_PRICE_GAP_PCT in <60s     → force HOLD
4. Cooldown              — same direction within window    → force HOLD
5. Daily quota           — > MAX_DAILY_DECISIONS per day   → force HOLD

Any check that fires downgrades the decision to HOLD and records the
reason. Only *non-HOLD* decisions are subject to the checks: a decision
that arrived as HOLD passes trivially (`passed=True, checks_failed=[]`),
matching the output contract.

Observability (spec point 7): every downgrade increments a Redis counter
`engine:gate:blocked:{reason}` and logs a single structured event with
`ticker`, `original_action`, `final_action`, `reasons_blocked`.

Duplicate-HOLD suppression from Phase 1 is preserved, but now keyed on
the *final* action: a HOLD (genuine or downgraded) is not republished
when the previous decision was already a HOLD. A downgrade is therefore
emitted exactly once per state transition — enough for a dashboard to
see `passed=false` without spamming the stream every tick.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from src.models.decision import Action, RiskGate

logger = logging.getLogger(__name__)

# Quota counter lives slightly longer than a day so it self-cleans without
# ever expiring mid-day (26h covers the UTC-day key plus DST/clock slack).
_QUOTA_TTL_SECONDS = 26 * 60 * 60

# Price-gap window: a jump only looks like bad data if it happened fast.
_PRICE_GAP_WINDOW_SECONDS = 60.0

# All checks the gate runs, in evaluation order. Surfaced on every
# decision's `risk_gate.checks_run` regardless of outcome.
CHECKS_RUN = [
    "liquidity_floor",
    "manipulation_flag",
    "price_gap",
    "cooldown",
    "daily_quota",
]

_BUY_FAMILY = {Action.BUY, Action.STRONG_BUY}
_SELL_FAMILY = {Action.SELL, Action.STRONG_SELL}


class RiskSanityGate:
    """Final filter before publishing a decision."""

    def __init__(self, redis, store, config) -> None:
        self.redis = redis
        self.store = store
        self.config = config

    async def evaluate(
        self,
        ticker: str,
        action: Action,
        state: dict,
        now_ms: int | None = None,
    ) -> "GateResult":
        now_ms = now_ms if now_ms is not None else _now_ms()
        checks_failed: list[str] = []

        # Price-gap is a data-quality signal: detect (and WARN-log) it
        # regardless of the action so bad market data is always visible.
        price_gap_bad = await self._price_gap_bad(ticker, now_ms)

        if action != Action.HOLD:
            if _f(state, "liquidity_usd") < self.config.min_liquidity_usd:
                checks_failed.append("liquidity_below_floor")
            if _truthy(state.get("manipulation_flag")):
                checks_failed.append("manipulation_flagged")
            if price_gap_bad:
                checks_failed.append("price_gap_exceeded")
            if self._cooldown_active(action, state, now_ms):
                checks_failed.append("cooldown_active")
            # Quota is only checked/consumed when the decision would
            # otherwise survive — a decision blocked for another reason
            # must not eat into the day's budget.
            if not checks_failed and await self._quota_exceeded(ticker, now_ms):
                checks_failed.append("daily_quota_exceeded")

        passed = not checks_failed
        final_action = action if passed else Action.HOLD

        if checks_failed:
            await self._record_blocked(
                ticker,
                action,
                final_action,
                checks_failed,
                manipulation_reasons=state.get("manipulation_reasons"),
            )

        emitted_nonhold = final_action != Action.HOLD
        if emitted_nonhold:
            await self._consume_quota(ticker, now_ms)

        previous_action = state.get("last_decision")
        publish = not (
            final_action == Action.HOLD and previous_action == Action.HOLD.value
        )

        return GateResult(
            publish=publish,
            action=final_action,
            risk_gate=RiskGate(
                passed=passed,
                checks_run=list(CHECKS_RUN),
                checks_failed=checks_failed,
            ),
            emitted_nonhold=emitted_nonhold,
        )

    # ----- individual checks -----

    async def _price_gap_bad(self, ticker: str, now_ms: int) -> bool:
        gap = await self.store.compute_price_gap(ticker, now_ms)
        if gap is None:
            return False
        gap_pct, dt_seconds = gap
        if dt_seconds < _PRICE_GAP_WINDOW_SECONDS and (
            gap_pct > self.config.max_price_gap_pct
        ):
            logger.warning(
                "price gap detected — suspect bad market data",
                extra={
                    "ticker": ticker,
                    "gap_pct": round(gap_pct, 4),
                    "dt_seconds": round(dt_seconds, 3),
                    "max_price_gap_pct": self.config.max_price_gap_pct,
                },
            )
            return True
        return False

    def _cooldown_active(self, action: Action, state: dict, now_ms: int) -> bool:
        last_action = state.get("last_nonhold_action")
        last_at = state.get("last_nonhold_at_ms")
        if not last_action or last_at in (None, ""):
            return False
        if _family(action) != _family_str(last_action):
            return False
        try:
            last_at_ms = int(float(last_at))
        except (TypeError, ValueError):
            return False
        elapsed_min = (now_ms - last_at_ms) / 60_000.0
        return 0.0 <= elapsed_min < self.config.cooldown_minutes

    async def _quota_exceeded(self, ticker: str, now_ms: int) -> bool:
        raw = await self.redis.get(self._quota_key(ticker, now_ms))
        count = _to_int(raw)
        return count >= self.config.max_daily_decisions_per_ticker

    async def _consume_quota(self, ticker: str, now_ms: int) -> None:
        key = self._quota_key(ticker, now_ms)
        new = await self.redis.incr(key)
        if new == 1:
            await self.redis.expire(key, _QUOTA_TTL_SECONDS)

    # ----- observability -----

    async def _record_blocked(
        self,
        ticker: str,
        original: Action,
        final: Action,
        reasons: list[str],
        manipulation_reasons: str | None = None,
    ) -> None:
        for reason in reasons:
            await self.redis.incr(f"engine:gate:blocked:{reason}")
        extra = {
            "ticker": ticker,
            "original_action": original.value,
            "final_action": final.value,
            "reasons_blocked": reasons,
        }
        # When the block is a manipulation flag, surface the detector's
        # heuristic reasons so the logs show *why* (Phase 5 Part B).
        if "manipulation_flagged" in reasons and manipulation_reasons:
            extra["manipulation_reasons"] = manipulation_reasons
        logger.info("risk gate blocked decision", extra=extra)

    # ----- helpers -----

    @staticmethod
    def _quota_key(ticker: str, now_ms: int) -> str:
        day = datetime.fromtimestamp(now_ms / 1000, tz=timezone.utc).strftime(
            "%Y-%m-%d"
        )
        return f"engine:quota:{ticker}:{day}"


class GateResult:
    """Result of a risk-gate evaluation."""

    def __init__(
        self,
        publish: bool,
        action: Action,
        risk_gate: RiskGate,
        emitted_nonhold: bool = False,
    ) -> None:
        self.publish = publish
        self.action = action
        self.risk_gate = risk_gate
        # True when the gate let a non-HOLD decision through — the loop
        # uses this to stamp the cooldown timestamp on the state hash.
        self.emitted_nonhold = emitted_nonhold


def _family(action: Action) -> str:
    if action in _BUY_FAMILY:
        return "buy"
    if action in _SELL_FAMILY:
        return "sell"
    return "hold"


def _family_str(value: str) -> str:
    if value in ("BUY", "STRONG_BUY"):
        return "buy"
    if value in ("SELL", "STRONG_SELL"):
        return "sell"
    return "hold"


def _f(state: dict, key: str, default: float = 0.0) -> float:
    try:
        return float(state.get(key, default))
    except (TypeError, ValueError):
        return default


def _truthy(value) -> bool:
    if value is None:
        return False
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    return str(value).strip().lower() in ("1", "true", "yes")


def _to_int(value) -> int:
    if value is None:
        return 0
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _now_ms() -> int:
    import time

    return int(time.time() * 1000)
