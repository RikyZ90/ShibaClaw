"""Tests for Anthropic model-specific request parameters."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from shibaclaw.thinkers import anthropic_provider
from shibaclaw.thinkers.anthropic_provider import AnthropicThinker


def _response():
    return SimpleNamespace(content=[], stop_reason="end_turn", usage=None)


def _thinker(monkeypatch):
    thinker = AnthropicThinker(api_key="test-key")
    client = SimpleNamespace(messages=SimpleNamespace(create=AsyncMock(return_value=_response())))
    monkeypatch.setattr(thinker, "_client", client)
    return thinker


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "model",
    ["claude-opus-5-5", "anthropic/claude-sonnet-5-5"],
)
async def test_chat_omits_temperature_for_models_requiring_defaults(monkeypatch, model):
    thinker = _thinker(monkeypatch)

    await thinker.chat(
        [{"role": "user", "content": "Hello"}],
        model=model,
        temperature=0.2,
    )

    assert "temperature" not in thinker._client.messages.create.await_args.kwargs


class _FakeStream:
    def __init__(self):
        self.get_final_message = AsyncMock(return_value=_response())

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, traceback):
        return False

    def __aiter__(self):
        async def events():
            if False:
                yield None

        return events()


@pytest.mark.asyncio
async def test_chat_streaming_omits_temperature_for_models_requiring_defaults(monkeypatch):
    thinker = _thinker(monkeypatch)
    stream = _FakeStream()
    thinker._client.messages.stream = Mock(return_value=stream)

    await thinker.chat_streaming(
        [{"role": "user", "content": "Hello"}],
        model="claude-opus-4-8",
        temperature=0.2,
    )

    assert "temperature" not in thinker._client.messages.stream.call_args.kwargs


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "model",
    ["claude-sonnet-4-6", "claude-opus-4-5-20251101"],
)
async def test_chat_keeps_temperature_for_earlier_models(monkeypatch, model):
    thinker = _thinker(monkeypatch)

    await thinker.chat(
        [{"role": "user", "content": "Hello"}],
        model=model,
        temperature=0.2,
    )

    assert thinker._client.messages.create.await_args.kwargs["temperature"] == 0.2


@pytest.mark.parametrize(
    ("model", "expected"),
    [
        ("claude-opus-4-7", False),
        ("claude-opus-4-8", False),
        ("claude-opus-5", False),
        ("claude-opus-5-5", False),
        ("claude-sonnet-5-5", False),
        ("claude-haiku-5-5", False),
        ("claude-fable-5-2", False),
        ("claude-mythos-5-1", False),
        ("us.anthropic.claude-opus-5-5-v1:0", False),
        ("anthropic.claude-opus-4-8-v1:0", False),
        ("eu.anthropic.claude-opus-4-8-v1:0", False),
        ("global.anthropic.claude-sonnet-5-5-v1:0", False),
        ("anthropic.claude-opus-4-8-20260101-v2:0", False),
        ("anthropic/claude-sonnet-5-5", False),
        ("CLAUDE-OPUS-5-5", False),
        ("claude-opus-4.8", False),
        ("claude-opus-5-5[1m]", False),
        ("claude-3-7-sonnet-20250219", True),
        ("claude-sonnet-4-5-20250929", True),
        ("claude-opus-4-20250514", True),
        ("claude-opus-4-20250514-v2:0", True),
        ("claude-opus-4-1-20250805", True),
        ("claude-haiku-4-5-20251001", True),
        ("claude-sonnet-4-6", True),
        ("claude-opus-4-6", True),
        ("claude-sonnet-4-6-20260101", True),
        ("claude-instant-1.2", True),
        ("claude-2.1", True),
        ("my-claude-opus-5-proxy", True),
        ("claude-3-5-haiku-20241022", True),
        ("raw-model", True),
    ],
)
def test_accepts_sampling_params(model, expected):
    helper = getattr(anthropic_provider, "_accepts_sampling_params")

    assert helper(model) is expected
