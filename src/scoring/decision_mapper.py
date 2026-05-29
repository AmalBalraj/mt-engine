from src.models.decision import Action

# Thresholds match ARCHITECTURE.md "Decision Mapper". Boundary values land in
# the *more aggressive* bucket (>= 0.7 STRONG_BUY, >= 0.4 BUY, etc.) so the
# numeric tests below are unambiguous.
STRONG_BUY_THRESHOLD = 0.7
BUY_THRESHOLD = 0.4
SELL_THRESHOLD = -0.4
STRONG_SELL_THRESHOLD = -0.7


def map_score_to_action(score: float) -> Action:
    if score >= STRONG_BUY_THRESHOLD:
        return Action.STRONG_BUY
    if score >= BUY_THRESHOLD:
        return Action.BUY
    if score <= STRONG_SELL_THRESHOLD:
        return Action.STRONG_SELL
    if score <= SELL_THRESHOLD:
        return Action.SELL
    return Action.HOLD
