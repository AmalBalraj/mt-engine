from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone


DEFAULT_CREDIBILITY = 0.5


@dataclass
class InboundSocialPost:
    id: str
    source: str
    channel: str
    body: str
    tickers_mentioned: list[str]
    author_credibility: float = DEFAULT_CREDIBILITY
    raw_score: int = 0
    reply_count: int = 0
    share_count: int = 0
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def engagement_score(self) -> int:
        """Coarse engagement proxy = likes/upvotes + replies + shares. Used by
        the Tier 3 LLM-escalation gate (high-engagement, low-confidence posts)."""
        return self.raw_score + self.reply_count + self.share_count

    @classmethod
    def from_json(cls, raw: str | bytes) -> "InboundSocialPost":
        if isinstance(raw, bytes):
            raw = raw.decode()
        data = json.loads(raw)
        author = data.get("author") or {}
        # mt-scraper publishes `credibility_score`; the spec sample showed
        # `credibility`. Accept either so the engine isn't coupled to one wording.
        cred = _to_float(author.get("credibility"))
        if cred is None:
            cred = _to_float(author.get("credibility_score"))
        return cls(
            id=str(data.get("id", "")),
            source=data["source"],
            channel=data.get("channel", ""),
            body=data.get("body", ""),
            tickers_mentioned=list(data.get("tickers_mentioned") or []),
            author_credibility=cred if cred is not None else DEFAULT_CREDIBILITY,
            raw_score=int(data.get("raw_score", 0) or 0),
            reply_count=int(data.get("reply_count", 0) or 0),
            share_count=int(data.get("share_count", 0) or 0),
            created_at=_parse_ts(data.get("created_at")),
        )


@dataclass
class InboundMarketSnapshot:
    id: str
    channel: str
    tickers_mentioned: list[str]
    price_usd: float | None
    volume_24h: float | None
    liquidity_usd: float | None
    buy_sell_ratio: float | None
    price_change_24h: float | None
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @classmethod
    def from_json(cls, raw: str | bytes) -> "InboundMarketSnapshot":
        if isinstance(raw, bytes):
            raw = raw.decode()
        data = json.loads(raw)
        meta = data.get("raw_metadata") or {}
        return cls(
            id=str(data.get("id", "")),
            channel=data.get("channel", ""),
            tickers_mentioned=list(data.get("tickers_mentioned") or []),
            price_usd=_to_float(meta.get("price_usd")),
            volume_24h=_to_float(meta.get("volume_24h")),
            liquidity_usd=_to_float(meta.get("liquidity_usd")),
            buy_sell_ratio=_to_float(meta.get("buy_sell_ratio")),
            price_change_24h=_to_float(meta.get("price_change_24h")),
            created_at=_parse_ts(data.get("created_at")),
        )


def _parse_ts(value) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def _to_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None
