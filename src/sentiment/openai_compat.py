"""Minimal async OpenAI-compatible chat client (aiohttp-backed).

DeepSeek's API is OpenAI-compatible, so Tier 3 can talk to it without pulling
in the heavyweight `openai` SDK — `aiohttp` is already a dependency. The shape
deliberately mirrors `openai.AsyncOpenAI`'s `client.chat.completions.create(...)`
returning `resp.choices[0].message.content`, so swapping in the real SDK later
(`pip install openai`) is a one-line change in `__main__.py` with no edits to
`LlmEscalator`.

Used by the Tier 3 escalator when `LLM_PROVIDER` is `deepseek` (or any other
OpenAI-compatible endpoint via `LLM_BASE_URL`).
"""

from __future__ import annotations

from dataclasses import dataclass

import aiohttp


@dataclass
class _Message:
    content: str


@dataclass
class _Choice:
    message: _Message


@dataclass
class _Completion:
    choices: list[_Choice]


class _Completions:
    def __init__(self, client: "OpenAICompatClient"):
        self._client = client

    async def create(
        self,
        *,
        model: str,
        messages: list[dict],
        max_tokens: int = 128,
        temperature: float = 0.0,
        **_extra,
    ) -> _Completion:
        url = self._client.base_url.rstrip("/") + "/chat/completions"
        payload = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
            "stream": False,
        }
        headers = {
            "Authorization": f"Bearer {self._client.api_key}",
            "Content-Type": "application/json",
        }
        timeout = aiohttp.ClientTimeout(total=self._client.timeout_seconds)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            async with session.post(url, json=payload, headers=headers) as resp:
                resp.raise_for_status()
                data = await resp.json()
        choices = [
            _Choice(message=_Message(content=(c.get("message") or {}).get("content", "")))
            for c in data.get("choices", [])
        ]
        return _Completion(choices=choices)


class _Chat:
    def __init__(self, client: "OpenAICompatClient"):
        self.completions = _Completions(client)


class OpenAICompatClient:
    """Tiny stand-in for `openai.AsyncOpenAI`. Exposes
    `client.chat.completions.create(model=, messages=, max_tokens=)`."""

    def __init__(self, *, api_key: str, base_url: str, timeout_seconds: float = 20.0):
        self.api_key = api_key
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.chat = _Chat(self)


__all__ = ["OpenAICompatClient"]
