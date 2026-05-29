"""Phase 3 — composite scorer math, velocity z-score, confluence, clipping."""
import json
import math

import pytest

from src.scoring.scorer import (
    CONFLUENCE_BONUS_MAGNITUDE,
    PRICE_SCALE,
    SENTIMENT_SCALE,
    VELOCITY_SCALE,
    CompositeScorer,
    _velocity_zscore,
)
from src.scoring.weights import ScoringWeights


WEIGHTS = ScoringWeights()  # defaults — match config/weights.yaml


def test_velocity_zscore_poisson_approximation():
    # baseline = 24 / 12 = 2.0; current = 8 → z = (8 - 2) / sqrt(2) ≈ 4.243.
    z = _velocity_zscore(count_5m=8, count_1h=24)
    assert z == pytest.approx((8 - 2) / math.sqrt(2), rel=1e-6)


def test_velocity_zscore_short_circuits_when_no_history():
    # baseline = 6 / 12 = 0.5 < 1.0 floor → z = 0 (don't read a single new
    # mention as a "huge spike from zero").
    assert _velocity_zscore(count_5m=2, count_1h=6) == 0.0
    assert _velocity_zscore(count_5m=0, count_1h=0) == 0.0


def test_velocity_zscore_negative_when_current_under_baseline():
    # baseline = 24/12 = 2; current=0 → z = -2 / sqrt(2) ≈ -1.414.
    z = _velocity_zscore(count_5m=0, count_1h=24)
    assert z == pytest.approx(-2 / math.sqrt(2), rel=1e-6)


def _state_with(**fields) -> dict[str, str]:
    """Build a state hash the scorer can read. All values stringified."""
    return {k: str(v) for k, v in fields.items()}


def test_score_with_sentiment_only():
    """Sentiment +0.5 alone → w1 * tanh(0.5 * 2) = 0.30 * tanh(1.0)."""
    scorer = CompositeScorer(WEIGHTS)
    state = _state_with(
        sentiment_avg_15m=0.5,
        mention_count_5m=0,
        mention_count_1h=0,
    )
    result = scorer.score("JUP", state)

    expected = WEIGHTS.w1_sentiment * math.tanh(0.5 * SENTIMENT_SCALE)
    assert result.components.sentiment_signal == pytest.approx(math.tanh(1.0), rel=1e-6)
    assert result.components.velocity_signal == 0.0
    assert result.components.price_momentum_signal == 0.0
    assert result.components.confluence_bonus == 0.0
    assert result.components.manipulation_penalty == 0.0
    assert result.raw_score == pytest.approx(expected, rel=1e-6)
    assert result.score == pytest.approx(expected, rel=1e-6)
    assert result.components.raw_score_before_clip == pytest.approx(expected, rel=1e-6)


def test_score_with_all_components():
    """Hand-calc all five components combined."""
    scorer = CompositeScorer(WEIGHTS)
    state = _state_with(
        sentiment_avg_15m=0.4,
        mention_count_5m=10,
        mention_count_1h=36,  # baseline 3 → z = (10-3)/sqrt(3) ≈ 4.041
        price_change_5m=0.02,
        manipulation_penalty=0.0,
        # Confluence: twitter + telegram both positive, 5m count >0.
        source_breakdown_5m=json.dumps({"twitter": 3, "telegram": 2, "reddit": 0}),
        source_sentiment_5m=json.dumps({"twitter": 0.5, "telegram": 0.4, "reddit": 0}),
    )
    result = scorer.score("JUP", state)

    expected_sentiment = math.tanh(0.4 * SENTIMENT_SCALE)
    expected_velocity = math.tanh(((10 - 3) / math.sqrt(3)) / VELOCITY_SCALE)
    expected_price = math.tanh(0.02 * PRICE_SCALE)
    expected_confluence = CONFLUENCE_BONUS_MAGNITUDE
    raw = (
        WEIGHTS.w1_sentiment * expected_sentiment
        + WEIGHTS.w2_velocity * expected_velocity
        + WEIGHTS.w3_price_momentum * expected_price
        + WEIGHTS.w4_confluence * expected_confluence
        - WEIGHTS.w5_manipulation * 0.0
    )
    assert result.components.sentiment_signal == pytest.approx(expected_sentiment, rel=1e-6)
    assert result.components.velocity_signal == pytest.approx(expected_velocity, rel=1e-6)
    assert result.components.price_momentum_signal == pytest.approx(expected_price, rel=1e-6)
    assert result.components.confluence_bonus == expected_confluence
    assert result.raw_score == pytest.approx(raw, rel=1e-6)
    assert result.score == pytest.approx(raw, rel=1e-6)


def test_score_clipping_extreme_inputs_stay_in_range():
    """Extreme component values should not push the score outside [-1, 1]."""
    scorer = CompositeScorer(WEIGHTS)
    # Engineered manipulation_penalty that would push raw below -1.
    state = _state_with(
        sentiment_avg_15m=-1.0,
        mention_count_5m=0,
        mention_count_1h=120,  # baseline 10 → z = (0-10)/sqrt(10) ≈ -3.16
        price_change_5m=-1.0,
        manipulation_penalty=100.0,  # large negative pull
    )
    result = scorer.score("JUP", state)
    assert -1.0 <= result.score <= 1.0
    assert result.score == -1.0  # clipped to lower bound


def test_confluence_one_source_only_returns_zero():
    scorer = CompositeScorer(WEIGHTS)
    state = _state_with(
        sentiment_avg_15m=0.0,
        mention_count_5m=0,
        mention_count_1h=0,
        source_breakdown_5m=json.dumps({"twitter": 5, "telegram": 0, "reddit": 0}),
        source_sentiment_5m=json.dumps({"twitter": 0.5, "telegram": 0.0, "reddit": 0.0}),
    )
    result = scorer.score("JUP", state)
    assert result.components.confluence_bonus == 0.0


def test_confluence_two_sources_agreeing_positive():
    scorer = CompositeScorer(WEIGHTS)
    state = _state_with(
        sentiment_avg_15m=0.0,
        mention_count_5m=0,
        mention_count_1h=0,
        source_breakdown_5m=json.dumps({"twitter": 3, "telegram": 2, "reddit": 0}),
        source_sentiment_5m=json.dumps({"twitter": 0.5, "telegram": 0.6, "reddit": 0}),
    )
    result = scorer.score("JUP", state)
    assert result.components.confluence_bonus == pytest.approx(0.1, rel=1e-6)
    assert "cross_source_bullish" in result.reasons


def test_confluence_two_sources_agreeing_negative():
    scorer = CompositeScorer(WEIGHTS)
    state = _state_with(
        sentiment_avg_15m=0.0,
        mention_count_5m=0,
        mention_count_1h=0,
        source_breakdown_5m=json.dumps({"twitter": 3, "telegram": 2, "reddit": 0}),
        source_sentiment_5m=json.dumps({"twitter": -0.5, "telegram": -0.6, "reddit": 0}),
    )
    result = scorer.score("JUP", state)
    assert result.components.confluence_bonus == pytest.approx(-0.1, rel=1e-6)
    assert "cross_source_bearish" in result.reasons


def test_confluence_two_sources_disagreeing_returns_zero():
    scorer = CompositeScorer(WEIGHTS)
    state = _state_with(
        sentiment_avg_15m=0.0,
        mention_count_5m=0,
        mention_count_1h=0,
        source_breakdown_5m=json.dumps({"twitter": 3, "telegram": 2, "reddit": 0}),
        source_sentiment_5m=json.dumps({"twitter": 0.5, "telegram": -0.4, "reddit": 0}),
    )
    result = scorer.score("JUP", state)
    assert result.components.confluence_bonus == 0.0


def test_manipulation_penalty_subtracts_from_score():
    """Default 0 (Phase 5 wires real value); confirm scorer reads the field."""
    scorer = CompositeScorer(WEIGHTS)
    base = _state_with(
        sentiment_avg_15m=0.5,
        mention_count_5m=0,
        mention_count_1h=0,
        manipulation_penalty=0.0,
    )
    base_result = scorer.score("JUP", base)

    penalized = _state_with(
        sentiment_avg_15m=0.5,
        mention_count_5m=0,
        mention_count_1h=0,
        manipulation_penalty=1.0,
    )
    penalized_result = scorer.score("JUP", penalized)

    delta = base_result.raw_score - penalized_result.raw_score
    assert delta == pytest.approx(WEIGHTS.w5_manipulation, rel=1e-6)


def test_reasons_populated_for_dominant_signals():
    scorer = CompositeScorer(WEIGHTS)
    state = _state_with(
        sentiment_avg_15m=0.6,  # tanh(1.2) ≈ 0.83 → "positive_sentiment_momentum"
        mention_count_5m=20,
        mention_count_1h=24,  # baseline 2 → z very large → "velocity_spike"
        price_change_5m=0.03,  # tanh(0.6) ≈ 0.54 → "price_breaking_5m_high"
    )
    result = scorer.score("JUP", state)
    assert "positive_sentiment_momentum" in result.reasons
    assert "velocity_spike" in result.reasons
    assert "price_breaking_5m_high" in result.reasons


def test_missing_price_change_treated_as_zero():
    """No market history yet → price_change_5m absent → price_momentum_signal = 0."""
    scorer = CompositeScorer(WEIGHTS)
    state = _state_with(
        sentiment_avg_15m=0.5,
        mention_count_5m=0,
        mention_count_1h=0,
    )
    result = scorer.score("JUP", state)
    assert result.components.price_momentum_signal == 0.0
    assert result.price_change_5m is None
