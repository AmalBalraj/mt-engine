from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from enum import Enum


class Action(str, Enum):
    STRONG_BUY = "STRONG_BUY"
    BUY = "BUY"
    HOLD = "HOLD"
    SELL = "SELL"
    STRONG_SELL = "STRONG_SELL"


@dataclass
class ScoreComponents:
    sentiment_signal: float = 0.0
    velocity_signal: float = 0.0
    price_momentum_signal: float = 0.0
    confluence_bonus: float = 0.0
    manipulation_penalty: float = 0.0
    # Pre-clip composite. Lets a debugger see when the safety clip fired.
    raw_score_before_clip: float = 0.0


@dataclass
class DecisionContext:
    social_post_count_15m: int = 0
    avg_sentiment_15m: float = 0.0
    sentiment_avg_5m: float = 0.0
    sentiment_avg_1h: float = 0.0
    sentiment_momentum_5m: float = 0.0
    mention_count_5m: int = 0
    mention_count_1h: int = 0
    latest_price_usd: float | None = None
    price_change_5m: float | None = None
    liquidity_usd: float | None = None
    volume_24h: float | None = None
    source_breakdown: dict[str, int] = field(default_factory=dict)


@dataclass
class RiskGate:
    passed: bool = True
    checks_run: list[str] = field(default_factory=list)
    # Subset of checks_run that fired (empty when passed). A HOLD that
    # arrived as a HOLD has passed=True / checks_failed=[]; a BUY downgraded
    # to HOLD has passed=False / checks_failed=[...]. Per ARCHITECTURE.md.
    checks_failed: list[str] = field(default_factory=list)


@dataclass
class Decision:
    id: str
    ticker: str
    timestamp: datetime
    action: Action
    confidence: float
    composite_score: float
    components: ScoreComponents = field(default_factory=ScoreComponents)
    context: DecisionContext = field(default_factory=DecisionContext)
    reasons: list[str] = field(default_factory=list)
    risk_gate: RiskGate = field(default_factory=RiskGate)

    def to_json(self) -> str:
        data = asdict(self)
        data["action"] = self.action.value
        data["timestamp"] = self.timestamp.astimezone(timezone.utc).isoformat()
        return json.dumps(data, default=str)
