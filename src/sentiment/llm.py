"""Tier 3 sentiment — optional LLM escalation (Claude or DeepSeek).

Reserved for high-engagement posts FinBERT is unsure about. Off by default;
enabled with `LLM_ESCALATION_ENABLED=true`. The *eligibility* decision (flag
on, FinBERT confidence < 0.6, engagement > threshold) lives in the social
handler; this module owns the daily-cap accounting and the API call so both
are testable in isolation.

Two provider shapes are supported, chosen via `provider`:
  - "anthropic": injected client is an `AsyncAnthropic`; uses
    `client.messages.create(...)` and reads `message.content[].text`.
  - "openai"/"deepseek": injected client exposes the OpenAI shape
    `client.chat.completions.create(...)` and we read
    `resp.choices[0].message.content`. DeepSeek's API is OpenAI-compatible,
    so the same code path serves it (see `openai_compat.OpenAICompatClient`).

Either way the model returns the same compact JSON, parsed by `_parse_text`.

Cost control: a Redis counter `engine:llm:calls:{YYYY-MM-DD}` caps calls per
UTC day at `daily_cap`. Over cap → `score` returns None and the caller keeps
the FinBERT result.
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

# Providers whose client speaks the OpenAI chat-completions shape.
_OPENAI_SHAPE = {"openai", "deepseek"}

# Response budget. The payload is tiny JSON, but verbose models pad the
# `reason` field — keep enough headroom to close the object.
_MAX_TOKENS = 256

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
    """Daily-capped LLM escalation. `client` is an injected provider client
    (so tests can pass a mock); pass `client=None` to leave the tier disabled
    (every call returns None without touching Redis). `provider` selects the
    call/parse shape: "anthropic" (default) or "openai"/"deepseek"."""

    def __init__(
        self,
        client,
        redis,
        daily_cap: int = 200,
        model: str = DEFAULT_MODEL,
        provider: str = "anthropic",
    ):
        self.client = client
        self.redis = redis
        self.daily_cap = daily_cap
        self.model = model
        self.provider = provider

    async def score(self, body: str, *, now: datetime | None = None) -> LlmResult | None:
        if self.client is None:
            return None
        if not await self._reserve_call(now=now):
            logger.info("LLM daily cap reached — skipping Tier 3, keeping FinBERT result")
            return None
        try:
            text = await self._complete(body or "")
            return _parse_text(text)
        except Exception as e:  # noqa: BLE001 — never let Tier 3 break the pipeline
            logger.error(f"LLM escalation call failed ({self.provider}): {e}")
            return None

    async def _complete(self, body: str) -> str:
        """Call the provider and return the raw response text."""
        prompt = _PROMPT.format(body=body)
        if self.provider in _OPENAI_SHAPE:
            resp = await self.client.chat.completions.create(
                model=self.model,
                max_tokens=_MAX_TOKENS,
                messages=[{"role": "user", "content": prompt}],
            )
            return _extract_openai_text(resp)
        message = await self.client.messages.create(
            model=self.model,
            max_tokens=128,
            messages=[{"role": "user", "content": prompt}],
        )
        return _extract_text(message)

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


def _parse_text(text: str) -> LlmResult | None:
    """Pull the compact sentiment JSON object out of a raw model response.

    Falls back to a field-level regex when strict JSON parsing fails — verbose
    models (e.g. deepseek-v4-pro) sometimes get truncated by `max_tokens`
    mid-`reason`, leaving `sentiment`/`confidence` intact but the object
    unclosed. The numeric signal is what matters; the reason is cosmetic, so we
    salvage it rather than dropping a valid escalation."""
    if not text:
        return None
    match = re.search(r"\{.*\}", text, re.DOTALL)
    data: dict | None = None
    if match:
        try:
            data = json.loads(match.group(0))
        except (ValueError, TypeError):
            data = None
    if isinstance(data, dict):
        try:
            sentiment = float(data["sentiment"])
        except (KeyError, TypeError, ValueError):
            return _salvage(text)
        confidence_raw = data.get("confidence", 0.0)
        reason = str(data.get("reason", ""))
    else:
        return _salvage(text)
    try:
        confidence = float(confidence_raw)
    except (TypeError, ValueError):
        confidence = 0.0
    return LlmResult(
        sentiment=max(-1.0, min(1.0, sentiment)),
        confidence=max(0.0, min(1.0, confidence)),
        reason=reason[:200],
    )


def _salvage(text: str) -> LlmResult | None:
    """Last-ditch field extraction for malformed/truncated JSON."""
    sm = re.search(r'"sentiment"\s*:\s*(-?\d+(?:\.\d+)?)', text)
    if not sm:
        return None
    cm = re.search(r'"confidence"\s*:\s*(\d+(?:\.\d+)?)', text)
    rm = re.search(r'"reason"\s*:\s*"([^"]*)', text)
    try:
        sentiment = float(sm.group(1))
        confidence = float(cm.group(1)) if cm else 0.0
    except (TypeError, ValueError):
        return None
    return LlmResult(
        sentiment=max(-1.0, min(1.0, sentiment)),
        confidence=max(0.0, min(1.0, confidence)),
        reason=(rm.group(1) if rm else "")[:200],
    )


def _extract_openai_text(resp) -> str:
    """Read text from an OpenAI/DeepSeek chat-completions response."""
    choices = getattr(resp, "choices", None)
    if choices is None and isinstance(resp, dict):
        choices = resp.get("choices")
    if not choices:
        return ""
    first = choices[0]
    message = getattr(first, "message", None)
    if message is None and isinstance(first, dict):
        message = first.get("message")
    content = getattr(message, "content", None)
    if content is None and isinstance(message, dict):
        content = message.get("content")
    return content or ""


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
