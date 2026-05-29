from __future__ import annotations

import logging

from src.manipulation.detector import text_signature
from src.models.inbound import InboundSocialPost
from src.publisher.scored import ScoredPostPublisher
from src.sentiment.batcher import FinBertBatcher
from src.sentiment.finbert import MODEL_NAME as FINBERT_MODEL
from src.sentiment.llm import MODEL_NAME as LLM_MODEL
from src.sentiment.llm import LlmEscalator
from src.sentiment.vader import VaderScorer, is_neutral
from src.state.store import TickerStateStore

logger = logging.getLogger("consumer.social")

# Tier 3 fires only when FinBERT is this unsure (per ARCHITECTURE.md).
LLM_CONFIDENCE_CEILING = 0.6


class SocialMessageHandler:
    """
    Phase 5 pipeline for `social:raw`:

        deserialize → watchlist filter → record mention (manipulation input)
          → VADER (Tier 1) score → neutral-filter (drop)
          → FinBERT (Tier 2) if a ticker survived Tier 1   [batched]
          → LLM (Tier 3) if enabled + FinBERT unsure + high engagement
          → per-ticker sentiment write + mention bump + refresh
          → XADD social:scored

    Tiers escalate but VADER's score is always preserved as `vader_sentiment`
    on the emitted ScoredPost. The `sentiment` field carries the highest tier
    that ran (LLM > FinBERT > VADER).

    Mentions are recorded for the manipulation detector *before* the neutral
    filter — coordinated posting is about behaviour, not sentiment, so even
    bland copy-paste posts must count. That write lands on a separate key
    (`engine:mentions:{ticker}`), never the state hash.
    """

    def __init__(
        self,
        store: TickerStateStore,
        watchlist: set[str],
        scorer: VaderScorer,
        scored_publisher: ScoredPostPublisher,
        finbert_batcher: FinBertBatcher | None = None,
        llm_escalator: LlmEscalator | None = None,
        llm_enabled: bool = False,
        llm_engagement_threshold: int = 100,
    ):
        self.store = store
        self.watchlist = watchlist
        self.scorer = scorer
        self.scored_publisher = scored_publisher
        self.finbert_batcher = finbert_batcher
        self.llm_escalator = llm_escalator
        self.llm_enabled = llm_enabled
        self.llm_engagement_threshold = llm_engagement_threshold

    async def __call__(self, payload: bytes) -> None:
        post = InboundSocialPost.from_json(payload)
        tickers = [t for t in post.tickers_mentioned if t in self.watchlist]
        if not tickers:
            return

        # Manipulation input: record every watchlist mention regardless of
        # sentiment (separate key — does not touch the state hash).
        sig = text_signature(post.body or "")
        for ticker in tickers:
            await self.store.record_mention(
                ticker,
                post_id=post.id,
                source=post.source,
                credibility=post.author_credibility,
                text_signature=sig,
            )

        # Tier 1 — VADER.
        scored = self.scorer.score(post)
        scored.tickers = tickers

        if is_neutral(scored.sentiment):
            logger.debug(
                f"neutral-drop id={post.id} compound={scored.sentiment:.3f} tickers={tickers}"
            )
            return

        vader_sentiment = scored.sentiment

        # Tier 2 — FinBERT (runs in addition to VADER; both kept). Eligibility:
        # survived Tier 1 (here) AND mentions a watchlist ticker (guaranteed by
        # the filter above).
        finbert_confidence: float | None = None
        if self.finbert_batcher is not None:
            fb = await self.finbert_batcher.submit(post.body or "")
            scored.sentiment = fb.sentiment
            scored.confidence = fb.confidence
            scored.model_used = FINBERT_MODEL
            scored.vader_sentiment = vader_sentiment
            finbert_confidence = fb.confidence

        # Tier 3 — LLM (optional). Only when enabled, FinBERT ran but is
        # unsure, and the post is high-engagement enough to be worth $.
        if (
            self.llm_enabled
            and self.llm_escalator is not None
            and finbert_confidence is not None
            and finbert_confidence < LLM_CONFIDENCE_CEILING
            and post.engagement_score > self.llm_engagement_threshold
        ):
            llm_result = await self.llm_escalator.score(post.body or "")
            if llm_result is not None:
                scored.sentiment = llm_result.sentiment
                scored.confidence = llm_result.confidence
                scored.model_used = LLM_MODEL
                # vader_sentiment already preserved from the FinBERT step.
                logger.debug(
                    f"llm-escalated id={post.id} sentiment={llm_result.sentiment:.3f} "
                    f"reason={llm_result.reason!r}"
                )

        for ticker in tickers:
            await self.store.record_sentiment(
                ticker,
                sentiment=scored.sentiment,
                weight=scored.credibility,
                post_id=scored.post_id,
                source=post.source,
            )
            await self.store.record_social_mention(ticker, post.source)
            await self.store.refresh_sentiment(ticker)
            # Keep the per-source 5m breakdown fresh so the confluence
            # bonus can read it on the next scorer tick without scanning.
            await self.store.refresh_source_breakdown(ticker)

        await self.scored_publisher.publish(scored)
        logger.debug(
            f"scored id={post.id} source={post.source} model={scored.model_used} "
            f"sentiment={scored.sentiment:.3f} vader={vader_sentiment:.3f} "
            f"cred={scored.credibility:.2f} tickers={tickers}"
        )
