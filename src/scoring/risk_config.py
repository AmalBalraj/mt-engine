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

    @classmethod
    def from_yaml(cls, path: str) -> "RiskConfig":
        try:
            with open(path) as f:
                data = yaml.safe_load(f) or {}
        except FileNotFoundError:
            data = {}
        return cls(**data)
