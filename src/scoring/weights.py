from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import yaml


@dataclass(frozen=True)
class ScoringWeights:
    """Composite-score component weights. Loaded from config/weights.yaml."""

    w1_sentiment: float = 0.30
    w2_velocity: float = 0.25
    w3_price_momentum: float = 0.30
    w4_confluence: float = 0.10
    w5_manipulation: float = 0.05

    @classmethod
    def from_yaml(cls, path: str | Path) -> "ScoringWeights":
        with open(path, "r") as fp:
            data = yaml.safe_load(fp) or {}
        return cls(
            w1_sentiment=float(data.get("w1_sentiment", cls.w1_sentiment)),
            w2_velocity=float(data.get("w2_velocity", cls.w2_velocity)),
            w3_price_momentum=float(data.get("w3_price_momentum", cls.w3_price_momentum)),
            w4_confluence=float(data.get("w4_confluence", cls.w4_confluence)),
            w5_manipulation=float(data.get("w5_manipulation", cls.w5_manipulation)),
        )


__all__ = ["ScoringWeights"]
