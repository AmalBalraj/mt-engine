from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime, timezone

from src.health.heartbeat import HeartbeatEmitter
from src.models.decision import (
    Decision,
    DecisionContext,
)
from src.publisher.publisher import DecisionPublisher
from src.scoring.decision_mapper import DecisionThresholds, map_score_to_action
from src.scoring.risk_gate import RiskSanityGate
from src.scoring.scorer import CompositeScorer, ScoreResult
from src.state.store import KNOWN_SOURCES, TickerStateStore

logger = logging.getLogger("scorer.loop")

SCORER_COMPONENT = "scorer"
PUBLISHER_COMPONENT = "publisher"


class ScoringLoop:
    def __init__(
        self,
        store: TickerStateStore,
        scorer: CompositeScorer,
        gate: RiskSanityGate,
        publisher: DecisionPublisher,
        heartbeat: HeartbeatEmitter,
        tickers: list[str],
        interval_seconds: int = 10,
        thresholds: DecisionThresholds | None = None,
    ):
        self.store = store
        self.scorer = scorer
        self.gate = gate
        self.publisher = publisher
        self.heartbeat = heartbeat
        self.tickers = tickers
        self.interval = interval_seconds
        self.thresholds = thresholds

    async def start(self) -> None:
        while True:
            await self._tick()
            await asyncio.sleep(self.interval)

    async def _tick(self) -> None:
        published = 0
        for ticker in self.tickers:
            try:
                # Refresh rolling windows first so the hash reflects evictions
                # even when no new posts/snapshots arrived since the last tick.
                await self.store.refresh_sentiment(ticker)
                await self.store.refresh_market(ticker)
                await self.store.refresh_source_breakdown(ticker)

                state = await self.store.get_snapshot(ticker)

                # Manipulation flag lives in a TTL'd key (auto-expiring), not
                # the state hash — inject it so the risk gate (which reads
                # state["manipulation_flag"]) sees the current value.
                flagged, manip_reasons = await self.store.get_manipulation(ticker)
                if flagged:
                    state["manipulation_flag"] = "true"
                    state["manipulation_reasons"] = json.dumps(manip_reasons)

                result = self.scorer.score(ticker, state)

                # Persist signals back to state so they're queryable for
                # debugging and so the JSON shape includes them next tick.
                await self.store.redis.hset(
                    self.store.key(ticker),
                    mapping={
                        "velocity_zscore": f"{result.velocity_zscore:.6f}",
                        "composite_score": f"{result.score:.6f}",
                    },
                )

                action = map_score_to_action(result.score, self.thresholds)
                now = datetime.now(timezone.utc)
                now_ms = int(now.timestamp() * 1000)
                gate_result = await self.gate.evaluate(
                    ticker, action, state, now_ms=now_ms, components=result.components
                )
                if not gate_result.publish:
                    logger.debug(f"gate suppressed {ticker} {action.value}")
                    continue

                decision = Decision(
                    id=f"decision:{ticker}:{now_ms}",
                    ticker=ticker,
                    timestamp=now,
                    action=gate_result.action,
                    confidence=abs(result.score),
                    composite_score=result.score,
                    components=result.components,
                    context=_context_from_state(state, result),
                    reasons=result.reasons,
                    risk_gate=gate_result.risk_gate,
                )
                await self.publisher.publish(decision)
                await self.store.record_decision(ticker, decision.action.value, now)
                # Reset the cooldown clock only for decisions that survived the
                # gate as a non-HOLD — so a downgrade-to-HOLD doesn't start a
                # cooldown of its own.
                if gate_result.emitted_nonhold:
                    await self.store.record_nonhold_decision(
                        ticker, decision.action.value, now_ms
                    )
                published += 1
            except Exception as e:
                logger.error(f"scoring tick failed for {ticker}: {e}")

        await self.heartbeat.emit(
            SCORER_COMPONENT, status="running", details={"tickers": len(self.tickers)}
        )
        await self.heartbeat.emit(
            PUBLISHER_COMPONENT, status="running", details={"published_this_tick": published}
        )


def _context_from_state(state: dict[str, str], result: ScoreResult) -> DecisionContext:
    def _f(key: str, default: float = 0.0) -> float:
        v = state.get(key)
        if v is None:
            return default
        try:
            return float(v)
        except ValueError:
            return default

    def _fopt(key: str) -> float | None:
        v = state.get(key)
        if v is None:
            return None
        try:
            return float(v)
        except ValueError:
            return None

    def _i(key: str) -> int:
        v = state.get(key)
        if v is None:
            return 0
        try:
            return int(float(v))
        except ValueError:
            return 0

    breakdown_raw = state.get("source_breakdown_5m")
    breakdown: dict[str, int] = {}
    if breakdown_raw:
        try:
            parsed = json.loads(breakdown_raw)
            if isinstance(parsed, dict):
                breakdown = {s: int(parsed.get(s, 0) or 0) for s in KNOWN_SOURCES}
        except (ValueError, TypeError):
            breakdown = {}
    if not breakdown:
        breakdown = {s: 0 for s in KNOWN_SOURCES}

    return DecisionContext(
        # 15m count of *non-neutral* scored posts.
        social_post_count_15m=_i("mention_count_15m"),
        avg_sentiment_15m=_f("sentiment_avg_15m"),
        sentiment_avg_5m=_f("sentiment_avg_5m"),
        sentiment_avg_1h=_f("sentiment_avg_1h"),
        sentiment_momentum_5m=_f("sentiment_momentum_5m"),
        mention_count_5m=_i("mention_count_5m"),
        mention_count_1h=_i("mention_count_1h"),
        latest_price_usd=_fopt("latest_price_usd"),
        price_change_5m=result.price_change_5m,
        liquidity_usd=_fopt("liquidity_usd"),
        volume_24h=_fopt("volume_24h"),
        source_breakdown=breakdown,
    )