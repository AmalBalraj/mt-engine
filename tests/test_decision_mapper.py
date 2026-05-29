import pytest

from src.models.decision import Action
from src.scoring.decision_mapper import map_score_to_action


@pytest.mark.parametrize(
    "score,expected",
    [
        # Strong buy upper side.
        (1.0, Action.STRONG_BUY),
        (0.71, Action.STRONG_BUY),
        # Boundary at +0.7 — falls into STRONG_BUY (the more aggressive bucket).
        (0.7, Action.STRONG_BUY),
        (0.69, Action.BUY),
        (0.5, Action.BUY),
        (0.41, Action.BUY),
        # Boundary at +0.4 — falls into BUY.
        (0.4, Action.BUY),
        (0.39, Action.HOLD),
        (0.0, Action.HOLD),
        (-0.39, Action.HOLD),
        # Boundary at -0.4 — falls into SELL.
        (-0.4, Action.SELL),
        (-0.41, Action.SELL),
        (-0.69, Action.SELL),
        # Boundary at -0.7 — falls into STRONG_SELL.
        (-0.7, Action.STRONG_SELL),
        (-0.71, Action.STRONG_SELL),
        (-1.0, Action.STRONG_SELL),
    ],
)
def test_score_thresholds(score, expected):
    assert map_score_to_action(score) is expected
