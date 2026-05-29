"""Tier 2/3 escalation rules at the social-handler level.

Uses a fake FinBERT batcher (records calls, returns a fixed result) so the
escalation *rule* is tested without the real model. Verifies:
  - VADER-neutral post → no FinBERT call
  - VADER-non-neutral + watchlist ticker → FinBERT call
  - off-watchlist post → no call
  - ScoredPost carries both `sentiment` (FinBERT) and `vader_sentiment`
  - Tier 3 fires only when enabled + FinBERT unsure + high engagement
"""

import json

import pytest

from src.consumers.social import SocialMessageHandler
from src.publisher.scored import ScoredPostPublisher
from src.sentiment.finbert import FinBertResult
from src.sentiment.vader import VaderScorer
from src.state.store import TickerStateStore


class _FakeBatcher:
    def __init__(self, result):
        self.result = result
        self.calls: list[str] = []

    async def submit(self, text):
        self.calls.append(text)
        return self.result


class _FakeLlm:
    def __init__(self, result):
        self.result = result
        self.calls = 0

    async def score(self, body, **_kw):
        self.calls += 1
        return self.result


def _payload(post_id, body, tickers, *, raw_score=0, cred=0.8, source="twitter"):
    return json.dumps(
        {
            "id": post_id,
            "source": source,
            "channel": "search:$JUP",
            "body": body,
            "tickers_mentioned": tickers,
            "author": {"username": "alice", "credibility": cred},
            "raw_score": raw_score,
            "created_at": "2026-05-28T14:22:00+00:00",
        }
    ).encode()


def _handler(redis_client, batcher=None, llm=None, llm_enabled=False, threshold=100):
    return SocialMessageHandler(
        store=TickerStateStore(redis_client),
        watchlist={"JUP"},
        scorer=VaderScorer(),
        scored_publisher=ScoredPostPublisher(redis_client),
        finbert_batcher=batcher,
        llm_escalator=llm,
        llm_enabled=llm_enabled,
        llm_engagement_threshold=threshold,
    )


@pytest.mark.asyncio
async def test_neutral_post_skips_finbert(redis_client):
    batcher = _FakeBatcher(FinBertResult(0.4, 0.95, {}))
    handler = _handler(redis_client, batcher=batcher)
    await handler(_payload("p1", "JUP exists.", ["JUP"]))
    assert batcher.calls == []                      # VADER neutral → no Tier 2
    assert await redis_client.xlen("social:scored") == 0


@pytest.mark.asyncio
async def test_offwatchlist_post_skips_finbert(redis_client):
    batcher = _FakeBatcher(FinBertResult(0.4, 0.95, {}))
    handler = _handler(redis_client, batcher=batcher)
    await handler(_payload("p2", "$XYZ super bullish amazing moon!", ["XYZ"]))
    assert batcher.calls == []
    assert await redis_client.xlen("social:scored") == 0


@pytest.mark.asyncio
async def test_nonneutral_watchlist_post_calls_finbert(redis_client):
    batcher = _FakeBatcher(FinBertResult(0.42, 0.95, {}))
    handler = _handler(redis_client, batcher=batcher)
    await handler(_payload("p3", "$JUP looking absolutely amazing, super bullish!", ["JUP"]))

    assert len(batcher.calls) == 1                  # Tier 2 ran once
    entries = await redis_client.xrange("social:scored")
    assert len(entries) == 1
    scored = json.loads(entries[0][1][b"data"])
    # sentiment is FinBERT's; vader_sentiment is preserved separately.
    assert scored["sentiment"] == pytest.approx(0.42)
    assert scored["model_used"] == "finbert"
    assert scored["vader_sentiment"] is not None
    assert scored["vader_sentiment"] > 0.3
    # State hash got the FinBERT-based sentiment.
    state = await TickerStateStore(redis_client).get_snapshot("JUP")
    assert float(state["sentiment_avg_5m"]) == pytest.approx(0.42, abs=1e-3)


@pytest.mark.asyncio
async def test_llm_not_called_when_disabled(redis_client):
    batcher = _FakeBatcher(FinBertResult(0.1, 0.4, {}))   # low confidence
    llm = _FakeLlm(None)
    handler = _handler(
        redis_client, batcher=batcher, llm=llm, llm_enabled=False, threshold=10
    )
    await handler(_payload("p4", "$JUP super bullish amazing!", ["JUP"], raw_score=500))
    assert llm.calls == 0                           # flag off → never called


@pytest.mark.asyncio
async def test_llm_called_when_eligible(redis_client):
    from src.sentiment.llm import LlmResult

    batcher = _FakeBatcher(FinBertResult(0.1, 0.4, {}))   # confidence < 0.6
    llm = _FakeLlm(LlmResult(sentiment=0.9, confidence=0.95, reason="bullish"))
    handler = _handler(
        redis_client, batcher=batcher, llm=llm, llm_enabled=True, threshold=100
    )
    # engagement_score = raw_score(500) > 100
    await handler(_payload("p5", "$JUP super bullish amazing!", ["JUP"], raw_score=500))

    assert llm.calls == 1
    scored = json.loads((await redis_client.xrange("social:scored"))[0][1][b"data"])
    assert scored["model_used"] == "llm"
    assert scored["sentiment"] == pytest.approx(0.9)


@pytest.mark.asyncio
async def test_llm_skipped_when_finbert_confident(redis_client):
    from src.sentiment.llm import LlmResult

    batcher = _FakeBatcher(FinBertResult(0.5, 0.95, {}))  # confidence >= 0.6
    llm = _FakeLlm(LlmResult(sentiment=0.9, confidence=0.95, reason="x"))
    handler = _handler(
        redis_client, batcher=batcher, llm=llm, llm_enabled=True, threshold=100
    )
    await handler(_payload("p6", "$JUP super bullish amazing!", ["JUP"], raw_score=500))
    assert llm.calls == 0                           # FinBERT sure → no Tier 3


@pytest.mark.asyncio
async def test_llm_skipped_when_low_engagement(redis_client):
    from src.sentiment.llm import LlmResult

    batcher = _FakeBatcher(FinBertResult(0.1, 0.4, {}))
    llm = _FakeLlm(LlmResult(sentiment=0.9, confidence=0.95, reason="x"))
    handler = _handler(
        redis_client, batcher=batcher, llm=llm, llm_enabled=True, threshold=100
    )
    # engagement_score = 5 <= 100 → no escalation despite low confidence
    await handler(_payload("p7", "$JUP super bullish amazing!", ["JUP"], raw_score=5))
    assert llm.calls == 0
