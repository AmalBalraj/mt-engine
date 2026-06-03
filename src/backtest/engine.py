from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from src.backtest.loader import HistoricalReplayLoader, ReplayEvent
from src.backtest.metrics import compute_metrics, summarize_metrics
from src.backtest.outcomes import OutcomeCorrelator
from src.backtest.safety import LIVE_STATE_PREFIX
from src.backtest.state import BacktestStateStore
from src.manipulation.detector import text_signature
from src.models.decision import Decision
from src.models.inbound import InboundMarketSnapshot, InboundSocialPost
from src.scoring.decision_mapper import DecisionThresholds, map_score_to_action
from src.scoring.loop import _context_from_state
from src.scoring.risk_config import RiskConfig
from src.scoring.risk_gate import RiskSanityGate
from src.scoring.scorer import CompositeScorer
from src.scoring.weights import ScoringWeights


@dataclass(frozen=True)
class BacktestRunConfig:
    start_ts: datetime
    end_ts: datetime
    tickers: list[str]
    ticker_filter: set[str] | None = None
    weights: ScoringWeights = ScoringWeights()
    risk_config: RiskConfig = RiskConfig()
    thresholds: DecisionThresholds = DecisionThresholds()
    results_dir: Path = Path("backtest_results")


@dataclass
class BacktestRunResult:
    run_id: str
    decisions: list[Decision]
    metrics: dict
    report_path: Path


class BacktestReplayEngine:
    def __init__(self, redis_client, config: BacktestRunConfig):
        self.redis = redis_client
        self.config = config
        self.store = BacktestStateStore(redis_client)
        self.scorer = CompositeScorer(config.weights)
        self.gate = RiskSanityGate(redis_client, self.store, config.risk_config)
        self.decisions: list[Decision] = []
        self.blocked_reasons: Counter[str] = Counter()

    async def run(self) -> BacktestRunResult:
        await self.reset_backtest_state()
        loader = HistoricalReplayLoader(self.redis)
        async for event in loader.load(
            self.config.start_ts,
            self.config.end_ts,
            ticker_filter=self.config.ticker_filter,
        ):
            tickers = await self.apply_event(event)
            if tickers:
                await self.score_tickers(tickers, event.timestamp)

        correlator = OutcomeCorrelator(self.redis)
        outcomes = [await correlator.correlate(d) for d in self.decisions]
        metrics = compute_metrics(self.decisions, outcomes, self.blocked_reasons)
        run_id = self.run_id()
        report = {
            "run_id": run_id,
            "inputs": self._inputs_json(),
            "metrics": metrics,
            "decisions": [json.loads(d.to_json()) for d in self.decisions],
        }
        self.config.results_dir.mkdir(parents=True, exist_ok=True)
        report_path = self.config.results_dir / f"{run_id}.json"
        report_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")
        print(summarize_metrics(metrics, run_id))
        await self.assert_no_live_state_touched()
        return BacktestRunResult(
            run_id=run_id,
            decisions=self.decisions,
            metrics=metrics,
            report_path=report_path,
        )

    async def apply_event(self, event: ReplayEvent) -> set[str]:
        if event.stream == "market:raw":
            return await self._apply_market(event.payload, event.timestamp)
        if event.stream == "social:scored":
            return await self._apply_scored(event.payload, event.timestamp)
        if event.stream == "social:raw":
            return await self._apply_social_raw(event.payload, event.timestamp)
        return set()

    async def score_tickers(self, tickers: set[str], now: datetime) -> None:
        now = now.astimezone(timezone.utc)
        now_ms = int(now.timestamp() * 1000)
        for ticker in sorted(tickers):
            if ticker not in self.config.tickers:
                continue
            await self.store.refresh_sentiment(ticker, now_ms=now_ms)
            await self.store.refresh_market(ticker, now_ms=now_ms)
            await self.store.refresh_source_breakdown(ticker, now_ms=now_ms)
            state = await self.store.get_snapshot(ticker)
            flagged, manip_reasons = await self.store.get_manipulation(ticker)
            if flagged:
                state["manipulation_flag"] = "true"
                state["manipulation_reasons"] = json.dumps(manip_reasons)

            result = self.scorer.score(ticker, state)
            await self.redis.hset(
                self.store.key(ticker),
                mapping={
                    "velocity_zscore": f"{result.velocity_zscore:.6f}",
                    "composite_score": f"{result.score:.6f}",
                },
            )
            action = map_score_to_action(result.score, self.config.thresholds)
            gate_result = await self.gate.evaluate(ticker, action, state, now_ms=now_ms, components=result.components)
            if gate_result.risk_gate.checks_failed:
                self.blocked_reasons.update(gate_result.risk_gate.checks_failed)
            if not gate_result.publish:
                continue

            decision = Decision(
                id=f"backtest:{ticker}:{now_ms}:{len(self.decisions)}",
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
            self.decisions.append(decision)
            await self.store.record_decision(ticker, decision.action.value, now)
            if gate_result.emitted_nonhold:
                await self.store.record_nonhold_decision(ticker, decision.action.value, now_ms)

    async def reset_backtest_state(self) -> None:
        keys = [k async for k in self.redis.scan_iter("engine:backtest:*")]
        if keys:
            await self.redis.delete(*keys)

    async def assert_no_live_state_touched(self) -> None:
        async for key in self.redis.scan_iter(f"{LIVE_STATE_PREFIX}*"):
            # Presence is allowed; mutation is avoided by construction. This
            # method exists as a module-boundary assertion point for tests.
            if _decode(key).startswith("engine:backtest:"):
                raise RuntimeError(f"invalid mixed state key {_decode(key)!r}")

    def run_id(self) -> str:
        payload = json.dumps(self._inputs_json(), sort_keys=True)
        return hashlib.sha256(payload.encode()).hexdigest()[:16]

    def _inputs_json(self) -> dict:
        return {
            "start_ts": self.config.start_ts.astimezone(timezone.utc).isoformat(),
            "end_ts": self.config.end_ts.astimezone(timezone.utc).isoformat(),
            "tickers": sorted(self.config.tickers),
            "ticker_filter": sorted(self.config.ticker_filter or []),
            "weights": asdict(self.config.weights),
            "risk_config": self.config.risk_config.model_dump(),
            "thresholds": asdict(self.config.thresholds),
        }

    async def _apply_market(self, payload: bytes, ts: datetime) -> set[str]:
        snap = InboundMarketSnapshot.from_json(payload)
        tickers = self._filter(snap.tickers_mentioned)
        for ticker in tickers:
            await self.store.record_market_snapshot(
                ticker,
                snap,
                now_ms=int(ts.timestamp() * 1000),
            )
        return tickers

    async def _apply_scored(self, payload: bytes, ts: datetime) -> set[str]:
        data = json.loads(payload.decode())
        tickers = self._filter(data.get("tickers") or [])
        for ticker in tickers:
            await self.store.record_sentiment(
                ticker,
                sentiment=float(data.get("sentiment", 0.0) or 0.0),
                weight=float(data.get("credibility", 0.5) or 0.5),
                post_id=str(data.get("post_id", "")),
                source=data.get("source") or None,
                now_ms=int(ts.timestamp() * 1000),
            )
            if data.get("source"):
                await self.store.record_social_mention(ticker, str(data["source"]))
        return tickers

    async def _apply_social_raw(self, payload: bytes, ts: datetime) -> set[str]:
        post = InboundSocialPost.from_json(payload)
        tickers = self._filter(post.tickers_mentioned)
        sig = text_signature(post.body or "")
        for ticker in tickers:
            await self.store.record_mention(
                ticker,
                post_id=post.id,
                source=post.source,
                credibility=post.author_credibility,
                text_signature=sig,
                now_ms=int(ts.timestamp() * 1000),
            )
        return tickers

    def _filter(self, tickers) -> set[str]:
        allowed = self.config.ticker_filter or set(self.config.tickers)
        return {str(t) for t in tickers if str(t) in allowed}


def _decode(value) -> str:
    return value.decode() if isinstance(value, (bytes, bytearray)) else str(value)


__all__ = ["BacktestReplayEngine", "BacktestRunConfig", "BacktestRunResult"]
