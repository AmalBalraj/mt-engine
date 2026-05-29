from datetime import datetime, timezone

import pytest

from src.models.inbound import InboundSocialPost
from src.sentiment.vader import NEUTRAL_THRESHOLD, VaderScorer, is_neutral


def _post(body: str, *, post_id: str = "post:1", credibility: float = 0.5) -> InboundSocialPost:
    return InboundSocialPost(
        id=post_id,
        source="twitter",
        channel="search:$JUP",
        body=body,
        tickers_mentioned=["JUP"],
        author_credibility=credibility,
        created_at=datetime(2026, 5, 28, 14, 22, tzinfo=timezone.utc),
    )


@pytest.fixture(scope="module")
def scorer() -> VaderScorer:
    return VaderScorer()


def test_clearly_bullish_text_is_positive(scorer):
    out = scorer.score(_post("This is amazing news, best project ever, super bullish!"))
    assert out.sentiment > 0.5
    assert out.confidence == pytest.approx(abs(out.sentiment))
    assert out.model_used == "vader"
    assert out.tickers == ["JUP"]


def test_clearly_bearish_text_is_negative(scorer):
    out = scorer.score(_post("Absolutely terrible, worst dump, this project is dead and broken"))
    assert out.sentiment < -0.5


def test_neutral_text_is_filtered(scorer):
    out = scorer.score(_post("the meeting starts at noon"))
    assert is_neutral(out.sentiment)
    assert abs(out.sentiment) < NEUTRAL_THRESHOLD


def test_credibility_propagates(scorer):
    out = scorer.score(_post("love it, super bullish, amazing", credibility=0.9))
    assert out.credibility == 0.9


def test_is_neutral_boundary():
    # Boundary points themselves are *not* dropped — only the strict interior.
    assert is_neutral(0.0)
    assert is_neutral(0.05)
    assert not is_neutral(NEUTRAL_THRESHOLD)
    assert not is_neutral(-NEUTRAL_THRESHOLD)
    assert not is_neutral(0.5)
    assert not is_neutral(-0.5)
