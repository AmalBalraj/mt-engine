"""Tier 3 sentiment — optional LLM escalation (Claude Haiku).

Reserved for high-engagement posts FinBERT is unsure about. Off by default;
enabled with `LLM_ESCALATION_ENABLED=true`. The *eligibility* decision (flag
on, FinBERT confidence < 0.6, engagement > threshold) lives in the social
handler; this module owns the daily-cap accounting and the API call so both
are testable in isolation.

Cost control: a Redis counter `engine:llm:calls:{YYYY-MM-DD}` caps calls per
UTC day at `daily_cap`. Over cap → `score` returns None and the caller keeps
the FinBERT result.

`anthropic` is imported lazily so the package stays optional.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger("sentiment.llm")

MODEL_NAME = "llm"
DEFAULT_MODEL = "claude-haiku-4-5-20251001"

# Counter lives slightly longer than a day so it self-cleans (same pattern as
# the risk gate's quota key).
_CAP_TTL_SECONDS = 26 * 60 * 60

_PROMPT = (
    "You are a crypto-market sentiment classifier. Read the social post below "
    "and judge its sentiment toward the crypto token(s) it discusses.\n\n"
    "Respond with ONLY a compact JSON object, no prose, in exactly this shape:\n"
    '{{"sentiment": <float -1.0..1.0>, "confidence": <float 0.0..1.0>, '
    '"reason": "<one short line>"}}\n\n'
    "sentiment: -1 = very bearish, 0 = neutral, +1 = very bullish.\n"
    "confidence: how sure you are.\n\n"
    "Post:\n{body}"
)


@dataclass
class LlmResult:
    sentiment: float
    confidence: float
    reason: str


class LlmEscalator:
    """Daily-capped Claude Haiku escalation. `client` is an AsyncAnthropic
    instance (injected so tests can pass a mock); pass `client=None` to leave
    the tier disabled (every call returns None without touching Redis)."""

    def __init__(
        self,
        client,
        redis,
        daily_cap: int = 200,
        model: str = DEFAULT_MODEL,
    ):
        self.client = client
        self.redis = redis
        self.daily_cap = daily_cap
        self.model = model

    async def score(self, body: str, *, now: datetime | None = None) -> LlmResult | None:
        if self.client is None:
            return None
        if not await self._reserve_call(now=now):
            logger.info("LLM daily cap reached — skipping Tier 3, keeping FinBERT result")
            return None
        try:
            message = await self.client.messages.create(
                model=self.model,
                max_tokens=128,
                messages=[{"role": "user", "content": _PROMPT.format(body=body or "")}],
            )
            return _parse_response(message)
        except Exception as e:  # noqa: BLE001 — never let Tier 3 break the pipeline
            logger.error(f"LLM escalation call failed: {e}")
            return None

    async def _reserve_call(self, *, now: datetime | None = None) -> bool:
        key = self._cap_key(now)
        current = _to_int(await self.redis.get(key))
        if current >= self.daily_cap:
            return False
        new = await self.redis.incr(key)
        if new == 1:
            await self.redis.expire(key, _CAP_TTL_SECONDS)
        return True

    @staticmethod
    def _cap_key(now: datetime | None = None) -> str:
        day = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).strftime(
            "%Y-%m-%d"
        )
        return f"engine:llm:calls:{day}"


def _parse_response(message) -> LlmResult | None:
    """Pull the JSON object out of a Claude messages response."""
    text = _extract_text(message)
    if not text:
        return None
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        return None
    try:
        data = json.loads(match.group(0))
    except (ValueError, TypeError):
        return None
    try:
        sentiment = max(-1.0, min(1.0, float(data["sentiment"])))
        confidence = max(0.0, min(1.0, float(data.get("confidence", 0.0))))
    except (KeyError, TypeError, ValueError):
        return None
    return LlmResult(
        sentiment=sentiment,
        confidence=confidence,
        reason=str(data.get("reason", ""))[:200],
    )


def _extract_text(message) -> str:
    content = getattr(message, "content", None)
    if content is None and isinstance(message, dict):
        content = message.get("content")
    if isinstance(content, str):
        return content
    if not content:
        return ""
    parts: list[str] = []
    for block in content:
        text = getattr(block, "text", None)
        if text is None and isinstance(block, dict):
            text = block.get("text")
        if text:
            parts.append(text)
    return "".join(parts)


def _to_int(value) -> int:
    if value is None:
        return 0
    if isinstance(value, (bytes, bytearray)):
        value = value.decode("utf-8")
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


__all__ = ["LlmEscalator", "LlmResult", "MODEL_NAME", "DEFAULT_MODEL"]
