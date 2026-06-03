"""OpenAI-compatible client tests — request shape and response parsing.

The HTTP POST is faked so no network is touched; we assert the URL, auth
header, payload, and that the response is unwrapped to the expected text.
"""

import pytest

from src.sentiment.openai_compat import OpenAICompatClient


class _FakeResponse:
    def __init__(self, payload, status=200):
        self._payload = payload
        self.status = status

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")

    async def json(self):
        return self._payload

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeSession:
    """Captures the POST args and returns a canned response."""

    last = {}

    def __init__(self, *_a, **_kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    def post(self, url, json=None, headers=None):
        _FakeSession.last = {"url": url, "json": json, "headers": headers}
        return _FakeResponse(
            {"choices": [{"message": {"content": '{"sentiment":0.5}'}}]}
        )


@pytest.mark.asyncio
async def test_request_shape_and_parse(monkeypatch):
    monkeypatch.setattr("src.sentiment.openai_compat.aiohttp.ClientSession", _FakeSession)
    client = OpenAICompatClient(api_key="sk-test", base_url="https://api.deepseek.com")

    resp = await client.chat.completions.create(
        model="deepseek-chat",
        messages=[{"role": "user", "content": "hi"}],
        max_tokens=128,
    )

    sent = _FakeSession.last
    assert sent["url"] == "https://api.deepseek.com/chat/completions"
    assert sent["headers"]["Authorization"] == "Bearer sk-test"
    assert sent["json"]["model"] == "deepseek-chat"
    assert sent["json"]["stream"] is False
    assert resp.choices[0].message.content == '{"sentiment":0.5}'


@pytest.mark.asyncio
async def test_base_url_trailing_slash_normalized(monkeypatch):
    monkeypatch.setattr("src.sentiment.openai_compat.aiohttp.ClientSession", _FakeSession)
    client = OpenAICompatClient(api_key="k", base_url="https://api.deepseek.com/v1/")
    await client.chat.completions.create(model="m", messages=[])
    assert _FakeSession.last["url"] == "https://api.deepseek.com/v1/chat/completions"
