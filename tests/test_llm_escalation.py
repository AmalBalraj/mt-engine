"""Tier 3 LLM escalator tests — disabled, enabled, and daily-cap paths."""

import pytest

from src.sentiment.llm import LlmEscalator


class _FakeMessages:
    def __init__(self, text):
        self._text = text
        self.calls = 0

    async def create(self, **_kwargs):
        self.calls += 1

        class _Block:
            text = self._text

        class _Msg:
            content = [_Block()]

        return _Msg()


class _FakeClient:
    def __init__(self, text):
        self.messages = _FakeMessages(text)


_GOOD_JSON = '{"sentiment": 0.8, "confidence": 0.9, "reason": "clearly bullish"}'


@pytest.mark.asyncio
async def test_disabled_when_client_none(redis_client):
    esc = LlmEscalator(client=None, redis=redis_client, daily_cap=200)
    assert await esc.score("anything") is None


@pytest.mark.asyncio
async def test_enabled_calls_api_and_parses(redis_client):
    client = _FakeClient(_GOOD_JSON)
    esc = LlmEscalator(client=client, redis=redis_client, daily_cap=200)
    result = await esc.score("$JUP mooning hard")
    assert client.messages.calls == 1
    assert result is not None
    assert result.sentiment == pytest.approx(0.8)
    assert result.confidence == pytest.approx(0.9)
    assert result.reason == "clearly bullish"


@pytest.mark.asyncio
async def test_daily_cap_blocks_call(redis_client):
    client = _FakeClient(_GOOD_JSON)
    esc = LlmEscalator(client=client, redis=redis_client, daily_cap=3)
    # Pre-fill the counter to the cap.
    await redis_client.set(LlmEscalator._cap_key(), 3)

    result = await esc.score("$JUP mooning hard")
    assert result is None                 # over cap → no call, FinBERT result kept
    assert client.messages.calls == 0


@pytest.mark.asyncio
async def test_cap_counter_increments_and_expires(redis_client):
    client = _FakeClient(_GOOD_JSON)
    esc = LlmEscalator(client=client, redis=redis_client, daily_cap=200)
    await esc.score("a")
    await esc.score("b")
    key = LlmEscalator._cap_key()
    assert int(await redis_client.get(key)) == 2
    assert 0 < await redis_client.ttl(key) <= 26 * 60 * 60


@pytest.mark.asyncio
async def test_unparseable_response_returns_none(redis_client):
    client = _FakeClient("sorry, I cannot help with that")
    esc = LlmEscalator(client=client, redis=redis_client, daily_cap=200)
    assert await esc.score("x") is None
