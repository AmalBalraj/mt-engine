from __future__ import annotations

import json
import math
from dataclasses import dataclass

from src.models.decision import ScoreComponents
from src.scoring.weights import ScoringWeights
from src.state.store import KNOWN_SOURCES


# Inputs are passed through tanh so any one over-the-top signal can't blow
# out the final composite. The pre-tanh scale factors below are arbitrary
# but chosen so a "normal" reading lands well inside the linear regime of
# tanh, and only outsized readings saturate it.
SENTIMENT_SCALE = 2.0   # avg in [-1,1]; ×2 puts ±0.5 at tanh≈±0.76
VELOCITY_SCALE = 3.0    # z=3 → tanh≈0.995, calibrated for "rare burst" feel
PRICE_SCALE = 20.0      # 5m change of ±5% → tanh(1.0) ≈ ±0.76

CONFLUENCE_BONUS_MAGNITUDE = 0.10

VELOCITY_BASELINE_FLOOR = 1.0  # baseline per-5m bucket below this is "no history"


@dataclass
class ScoreResult:
    score: float
    raw_score: float                  # pre-clip composite
    components: ScoreComponents
    reasons: list[str]
    velocity_zscore: float            # persisted back into state for visibility
    price_change_5m: float | None     # carries through to DecisionContext


class CompositeScorer:
    """
    Real Phase 3 scorer. Reads from the per-ticker state hash (set up by
    consumers + refresh_* helpers in TickerStateStore) and produces a
    composite score in [-1, 1] with per-component breakdown.

    Formula (per ARCHITECTURE.md):

        score = w1 * tanh(sentiment_avg_15m * 2)
              + w2 * tanh(velocity_zscore / 3)
              + w3 * tanh(price_change_5m * 20)
              + w4 * confluence_bonus
              - w5 * manipulation_penalty

    `confluence_bonus` and `manipulation_penalty` are read from state as
    pre-computed scalars. `velocity_zscore` is computed *here* from the
    rolling mention counts (which already live on the state hash) so the
    scorer can short-circuit when there isn't enough baseline history.
    """

    def __init__(self, weights: ScoringWeights):
        self.weights = weights

    def score(self, ticker: str, state: dict[str, str]) -> ScoreResult:
        sentiment_avg_15m = _f(state, "sentiment_avg_15m")
        count_5m = _i(state, "mention_count_5m")
        count_1h = _i(state, "mention_count_1h")
        price_change_5m = _fopt(state, "price_change_5m")
        manipulation_penalty = _f(state, "manipulation_penalty")

        velocity_z = _velocity_zscore(count_5m, count_1h)
        confluence_bonus, confluence_reason = _confluence_bonus(state)

        sentiment_signal = math.tanh(sentiment_avg_15m * SENTIMENT_SCALE)
        velocity_signal = math.tanh(velocity_z / VELOCITY_SCALE)
        # price_change_5m may be None if there isn't enough market history yet —
        # treat it as 0 so we don't punish/reward a ticker for missing data.
        pc = price_change_5m if price_change_5m is not None else 0.0
        price_momentum_signal = math.tanh(pc * PRICE_SCALE)

        w = self.weights
        raw = (
            w.w1_sentiment * sentiment_signal
            + w.w2_velocity * velocity_signal
            + w.w3_price_momentum * price_momentum_signal
            + w.w4_confluence * confluence_bonus
            - w.w5_manipulation * manipulation_penalty
        )
        score = max(-1.0, min(1.0, raw))

        components = ScoreComponents(
            sentiment_signal=sentiment_signal,
            velocity_signal=velocity_signal,
            price_momentum_signal=price_momentum_signal,
            confluence_bonus=confluence_bonus,
            manipulation_penalty=manipulation_penalty,
            raw_score_before_clip=raw,
        )
        reasons = _reasons(
            sentiment_signal=sentiment_signal,
            velocity_signal=velocity_signal,
            price_momentum_signal=price_momentum_signal,
            confluence_reason=confluence_reason,
            manipulation_penalty=manipulation_penalty,
        )

        return ScoreResult(
            score=score,
            raw_score=raw,
            components=components,
            reasons=reasons,
            velocity_zscore=velocity_z,
            price_change_5m=price_change_5m,
        )


def _velocity_zscore(count_5m: int, count_1h: int) -> float:
    """
    Poisson approximation: baseline expected per-5m bucket = count_1h / 12.
    z = (current - baseline) / sqrt(max(baseline, 1)). Short-circuited to 0
    when there's not enough history to call anything a spike.
    """
    baseline = count_1h / 12.0
    if baseline < VELOCITY_BASELINE_FLOOR:
        return 0.0
    return (count_5m - baseline) / math.sqrt(max(baseline, 1.0))


def _confluence_bonus(state: dict[str, str]) -> tuple[float, str | None]:
    """
    Read the per-source breakdown the social handler maintains.
    If ≥2 sources have count_5m > 0 AND their per-source 5m sentiment
    means share a sign, return ±0.10 (sign matches sentiment). Otherwise 0.
    Returns (bonus, reason_tag).
    """
    counts = _parse_json(state.get("source_breakdown_5m"))
    sentiments = _parse_json(state.get("source_sentiment_5m"))
    if not isinstance(counts, dict) or not isinstance(sentiments, dict):
        return 0.0, None

    active = [s for s in KNOWN_SOURCES if int(counts.get(s, 0) or 0) > 0]
    if len(active) < 2:
        return 0.0, None

    signs = []
    for src in active:
        avg = float(sentiments.get(src, 0.0) or 0.0)
        if avg > 0:
            signs.append(1)
        elif avg < 0:
            signs.append(-1)
        else:
            signs.append(0)
    if all(s == 1 for s in signs):
        return CONFLUENCE_BONUS_MAGNITUDE, "cross_source_bullish"
    if all(s == -1 for s in signs):
        return -CONFLUENCE_BONUS_MAGNITUDE, "cross_source_bearish"
    return 0.0, None


def _reasons(
    *,
    sentiment_signal: float,
    velocity_signal: float,
    price_momentum_signal: float,
    confluence_reason: str | None,
    manipulation_penalty: float,
) -> list[str]:
    """
    Short human-readable list of the dominant signals that pushed the
    score. Threshold (|x| > 0.2) is deliberately low so HOLD decisions
    still get *some* labels — useful for dashboards / debugging.
    """
    reasons: list[str] = []
    if sentiment_signal > 0.2:
        reasons.append("positive_sentiment_momentum")
    elif sentiment_signal < -0.2:
        reasons.append("negative_sentiment_momentum")
    if velocity_signal > 0.2:
        reasons.append("velocity_spike")
    elif velocity_signal < -0.2:
        reasons.append("velocity_drop")
    if price_momentum_signal > 0.2:
        reasons.append("price_breaking_5m_high")
    elif price_momentum_signal < -0.2:
        reasons.append("price_breaking_5m_low")
    if confluence_reason:
        reasons.append(confluence_reason)
    if manipulation_penalty > 0:
        reasons.append("manipulation_flag")
    return reasons


def _f(state: dict[str, str], key: str, default: float = 0.0) -> float:
    v = state.get(key)
    if v is None:
        return default
    try:
        return float(v)
    except ValueError:
        return default


def _fopt(state: dict[str, str], key: str) -> float | None:
    v = state.get(key)
    if v is None:
        return None
    try:
        return float(v)
    except ValueError:
        return None


def _i(state: dict[str, str], key: str, default: int = 0) -> int:
    v = state.get(key)
    if v is None:
        return default
    try:
        return int(float(v))
    except ValueError:
        return default


def _parse_json(value: str | None):
    if not value:
        return None
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return None


__all__ = ["CompositeScorer", "ScoreResult"]
