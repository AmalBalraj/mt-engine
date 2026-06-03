"""Risk-gate configuration loaded from config/risk.yaml (Pydantic).

Mirrors the weights loader's shape (a typed config object with a
`from_yaml` classmethod) but uses Pydantic for validation, per the
Phase 4 spec. Missing keys fall back to the documented defaults so a
partial or absent risk.yaml never crashes the engine.
"""

from __future__ import annotations

import yaml
from pydantic import BaseModel, Field


class RiskConfig(BaseModel):
    model_config = {"extra": "ignore", "frozen": True}

    min_liquidity_usd: float = Field(default=50_000.0)
    cooldown_minutes: float = Field(default=15.0)
    max_daily_decisions_per_ticker: int = Field(default=20)
    max_price_gap_pct: float = Field(default=10.0)
    # Block BUY/SELL when the latest market snapshot is older than this — guards
    # against trading on stale prices if the upstream feed (mt-scraper) stops.
    # Set <= 0 to disable. mt-scraper polls ~60s, so 300s = ~5 missed polls.
    max_market_staleness_seconds: float = Field(default=300.0)

    # Multi-signal quality gate: require at least this many signal components
    # (sentiment, velocity, price momentum) to be "active" (|value| > threshold)
    # before a non-HOLD decision can pass. Default 2 guards against single-signal
    # trades (e.g. pure price-momentum chasing without social confirmation).
    # Set to 1 to disable (allow single-signal trades).
    signal_quality_min_signals: int = Field(default=2, ge=1, le=3)
    signal_quality_active_threshold: float = Field(default=0.2)

    @classmethod
    def from_yaml(cls, path: str) -> "RiskConfig":
        try:
            with open(path) as f:
                data = yaml.safe_load(f) or {}
        except FileNotFoundError:
            data = {}
        return cls(**data)
