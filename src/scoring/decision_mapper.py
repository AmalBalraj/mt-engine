from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from src.models.decision import Action

# Load .env once at import time so from_env() sees the values.
_ENV_PATH = Path(__file__).resolve().parent.parent.parent / ".env"
if _ENV_PATH.exists():
    load_dotenv(_ENV_PATH)


@dataclass(frozen=True)
class DecisionThresholds:
    """Configurable action thresholds.

    Boundary values land in the *more aggressive* bucket
    (>= strong_buy → STRONG_BUY, >= buy → BUY, etc.).
    """

    strong_buy: float = 0.70
    buy: float = 0.40
    sell: float = -0.40
    strong_sell: float = -0.70

    @classmethod
    def from_env(cls) -> DecisionThresholds:
        return cls(
            strong_buy=float(os.getenv("DECISION_STRONG_BUY_THRESHOLD", "0.70")),
            buy=float(os.getenv("DECISION_BUY_THRESHOLD", "0.40")),
            sell=float(os.getenv("DECISION_SELL_THRESHOLD", "-0.40")),
            strong_sell=float(os.getenv("DECISION_STRONG_SELL_THRESHOLD", "-0.70")),
        )


def map_score_to_action(
    score: float, thresholds: DecisionThresholds | None = None
) -> Action:
    if thresholds is None:
        thresholds = DecisionThresholds()  # defaults
    if score >= thresholds.strong_buy:
        return Action.STRONG_BUY
    if score >= thresholds.buy:
        return Action.BUY
    if score <= thresholds.strong_sell:
        return Action.STRONG_SELL
    if score <= thresholds.sell:
        return Action.SELL
    return Action.HOLD
