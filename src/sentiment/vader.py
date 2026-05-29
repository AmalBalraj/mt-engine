from __future__ import annotations

from datetime import datetime, timezone

from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer

from src.models.inbound import InboundSocialPost
from src.models.scored import ScoredPost

MODEL_NAME = "vader"

# Per ARCHITECTURE.md "Tier 1 — VADER": posts with |compound| <= NEUTRAL_THRESHOLD
# are dropped before the state store ever sees them.
NEUTRAL_THRESHOLD = 0.1


class VaderScorer:
    """
    Tier 1 sentiment scorer. Rule-based, no model download, ~1ms per call.

    `compound` is VADER's [-1, 1] aggregate. We use it directly as the post's
    `sentiment` and `abs(compound)` as `confidence` (stronger polarity == more
    confident the post is non-neutral).
    """

    def __init__(self):
        self._analyzer = SentimentIntensityAnalyzer()

    def score(self, post: InboundSocialPost) -> ScoredPost:
        scores = self._analyzer.polarity_scores(post.body or "")
        compound = float(scores["compound"])
        return ScoredPost(
            post_id=post.id,
            tickers=list(post.tickers_mentioned),
            sentiment=compound,
            confidence=abs(compound),
            model_used=MODEL_NAME,
            credibility=post.author_credibility,
            source=post.source,
            scored_at=datetime.now(timezone.utc),
        )


def is_neutral(sentiment: float) -> bool:
    """Compound scores inside (-NEUTRAL_THRESHOLD, NEUTRAL_THRESHOLD) are filtered."""
    return -NEUTRAL_THRESHOLD < sentiment < NEUTRAL_THRESHOLD
