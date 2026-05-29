"""Manipulation detector (Phase 5, Part B).

Runs as a background task on a fixed interval. For each ticker it reads the
last 5 minutes of *mentions* (recorded by the social consumer into
`engine:mentions:{ticker}`) and applies three cheap, tunable heuristics. If
any fires it sets a TTL'd flag (`engine:manipulation:{ticker}`) the Phase 4
risk gate reads to force HOLD, and records the firing reasons so the gate's
logs show *why*.

Heuristics (flag if ANY fires):
  1. new_account_burst   — >50% of 5m mentions from credibility<0.3 authors,
                           and 5m count over a floor.
  2. text_similarity_cluster — >30% of 5m mentions share one normalized-text
                           signature (copy-paste shilling), with a min count.
  3. source_monoculture  — all 5m mentions from one source, count over a floor.

Designed to be backtestable: `evaluate(ticker, now_ms=...)` is pure w.r.t.
injected time and reads only the store, so Phase 6 can replay historical
mentions through it.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections import Counter
from dataclasses import dataclass, field

from src.manipulation.config import ManipulationConfig
from src.state.store import WINDOW_5M_MS, TickerStateStore

logger = logging.getLogger("manipulation.detector")

COMPONENT = "manipulation-detector"

_PUNCT_RE = re.compile(r"[^\w\s]", re.UNICODE)
_WS_RE = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Lowercase, strip punctuation, collapse + sort tokens. Two posts that
    differ only in word order, casing, or punctuation normalize to the same
    string — cheap copy-paste detection."""
    if not text:
        return ""
    lowered = _PUNCT_RE.sub(" ", text.lower())
    tokens = sorted(_WS_RE.sub(" ", lowered).split())
    return " ".join(tokens)


def text_signature(text: str) -> str:
    """Stable hash of the normalized text — the bucket key for clustering."""
    return hashlib.sha1(normalize_text(text).encode("utf-8")).hexdigest()


@dataclass
class ManipulationResult:
    flagged: bool
    reasons: list[str] = field(default_factory=list)
    count_5m: int = 0


class ManipulationDetector:
    def __init__(
        self,
        store: TickerStateStore,
        tickers: list[str],
        config: ManipulationConfig,
        heartbeat=None,
    ):
        self.store = store
        self.tickers = tickers
        self.config = config
        self.heartbeat = heartbeat

    async def start(self) -> None:
        while True:
            await self.scan_all()
            await asyncio.sleep(self.config.interval_seconds)

    async def scan_all(self, *, now_ms: int | None = None) -> int:
        """Evaluate every ticker once. Returns the number flagged this pass."""
        flagged = 0
        for ticker in self.tickers:
            try:
                result = await self.evaluate(ticker, now_ms=now_ms)
                if result.flagged:
                    flagged += 1
            except Exception as e:  # noqa: BLE001 — one bad ticker can't kill the loop
                logger.error(f"manipulation scan failed for {ticker}: {e}")
        if self.heartbeat is not None:
            await self.heartbeat.emit(
                COMPONENT, status="running", details={"flagged_this_pass": flagged}
            )
        return flagged

    async def evaluate(
        self, ticker: str, *, now_ms: int | None = None
    ) -> ManipulationResult:
        mentions = await self.store.get_recent_mentions(
            ticker, window_ms=WINDOW_5M_MS, now_ms=now_ms
        )
        count = len(mentions)
        reasons: list[str] = []

        if self._new_account_burst(mentions):
            reasons.append("new_account_burst")
        if self._text_similarity_cluster(mentions):
            reasons.append("text_similarity_cluster")
        if self._source_monoculture(mentions):
            reasons.append("source_monoculture")

        if reasons:
            await self.store.set_manipulation_flag(
                ticker, reasons, self.config.manipulation_ttl_seconds
            )
            logger.info(
                "manipulation flag set",
                extra={
                    "ticker": ticker,
                    "manipulation_reasons": reasons,
                    "count_5m": count,
                    "ttl_seconds": self.config.manipulation_ttl_seconds,
                },
            )
        return ManipulationResult(flagged=bool(reasons), reasons=reasons, count_5m=count)

    # ----- heuristics -----

    def _new_account_burst(self, mentions: list[dict]) -> bool:
        count = len(mentions)
        if count <= self.config.new_account_count_min:
            return False
        low_cred = sum(
            1
            for m in mentions
            if _to_float(m.get("cred")) < self.config.new_account_credibility_max
        )
        return (low_cred / count) > self.config.new_account_share_min

    def _text_similarity_cluster(self, mentions: list[dict]) -> bool:
        count = len(mentions)
        if count < self.config.text_similarity_min_count:
            return False
        buckets = Counter(m.get("h", "") for m in mentions)
        largest = max(buckets.values())
        return (largest / count) > self.config.text_similarity_share_min

    def _source_monoculture(self, mentions: list[dict]) -> bool:
        count = len(mentions)
        if count <= self.config.source_monoculture_count_min:
            return False
        sources = {m.get("src", "") for m in mentions}
        return len(sources) == 1


def _to_float(value, default: float = 1.0) -> float:
    # Default to 1.0 (max credibility) when missing — a mention with no
    # credibility data should NOT be treated as a suspicious new account.
    if value is None:
        return default
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


__all__ = [
    "ManipulationDetector",
    "ManipulationResult",
    "ManipulationConfig",
    "normalize_text",
    "text_signature",
    "COMPONENT",
]
