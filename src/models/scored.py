from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class ScoredPost:
    """
    A social post after sentiment scoring. Same `sentiment` is attributed
    to every ticker in `tickers` — per-ticker disambiguation is a later-tier
    (FinBERT/LLM) concern.
    """

    post_id: str
    tickers: list[str]
    sentiment: float
    confidence: float
    model_used: str
    credibility: float
    source: str = ""
    # When a later tier (FinBERT/LLM) overrides `sentiment`, the original
    # VADER compound is preserved here for comparison / future blending.
    # None when VADER was the only tier that ran.
    vader_sentiment: float | None = None
    scored_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_json(self) -> str:
        return json.dumps(
            {
                "post_id": self.post_id,
                "tickers": self.tickers,
                "sentiment": self.sentiment,
                "confidence": self.confidence,
                "model_used": self.model_used,
                "credibility": self.credibility,
                "source": self.source,
                "vader_sentiment": self.vader_sentiment,
                "scored_at": self.scored_at.astimezone(timezone.utc).isoformat(),
            }
        )
