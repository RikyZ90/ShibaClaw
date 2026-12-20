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


def _assistant_message(*blocks):
    tool_calls = [
        {
            "id": block["id"],
            "function": {"name": block["name"], "arguments": block.get("input", {})},
        }
        for block in blocks
        if block["type"] == "tool_use"
    ]
    return {
        "role": "assistant",
        "content": "",
        "content_blocks": list(blocks),
        "tool_calls": tool_calls,
    }


def _tool_use(tool_id):
    return {"type": "tool_use", "id": tool_id, "name": "lookup", "input": {}}


def _tool_result(tool_id):
    return {"role": "tool", "tool_call_id": tool_id, "content": f"result {tool_id}"}


def _thinking(kind="thinking"):
    if kind == "redacted_thinking":
        return {"type": kind, "data": "opaque"}
    return {"type": kind, "thinking": "plan", "signature": "signed"}


@pytest.mark.asyncio
async def test_chat_filters_invalid_native_content_blocks(monkeypatch):
    thinker = _thinker(monkeypatch)
    messages = [
        {
            "role": "assistant",
            "content": "",
            "content_blocks": [
                _thinking(),
                {"type": "text", "text": ""},
                {"type": "text", "text": "answer"},
                {"type": "thinking", "thinking": "unsigned", "signature": ""},
                _thinking("redacted_thinking"),
                _tool_use("tool-1"),
            ],
            "tool_calls": [
                {
                    "id": "tool-1",
                    "function": {"name": "lookup", "arguments": {}},
                }
            ],
        }
    ]

    await thinker.chat(messages, model="claude-opus-4-6")

    assert thinker._client.messages.create.await_args.kwargs["messages"] == [
        {
            "role": "assistant",
            "content": [
                _thinking(),
                {"type": "text", "text": "answer"},
                _thinking("redacted_thinking"),
                _tool_use("tool-1"),
            ],
        }
    ]


_OPEN_NO_THINKING = [
    {"role": "user", "content": "start"},
    _assistant_message(_tool_use("tool-1")),
    _tool_result("tool-1"),
]


@pytest.mark.parametrize(
    ("messages", "model", "expected_thinking", "keeps_temperature"),
    [
        (_OPEN_NO_THINKING, "claude-sonnet-4-5", None, True),
        (
            [*_OPEN_NO_THINKING, {"role": "user", "content": "steer"}],
            "claude-sonnet-4-5",
            None,
            True,
        ),
        (
            [
                *_OPEN_NO_THINKING,
                _assistant_message(_tool_use("tool-2")),
                _tool_result("tool-2"),
            ],
            "claude-sonnet-4-5",
            None,
            True,
        ),
        (
            [
                {"role": "user", "content": "start"},
                _assistant_message(_thinking(), _tool_use("tool-1")),
                _tool_result("tool-1"),
                _assistant_message(_tool_use("tool-2")),
                _tool_result("tool-2"),
            ],
            "claude-sonnet-4-5",
            {"type": "enabled", "budget_tokens": 16384},
            False,
        ),
        (
            [
                {"role": "user", "content": "start"},
                _assistant_message(_thinking("redacted_thinking"), _tool_use("tool-1")),
                _tool_result("tool-1"),
            ],
            "claude-sonnet-4-5",
            {"type": "enabled", "budget_tokens": 16384},
            False,
        ),
        (
            [
                *_OPEN_NO_THINKING,
                _assistant_message({"type": "text", "text": "done"}),
                {"role": "user", "content": "next turn"},
            ],
            "claude-sonnet-4-5",
            {"type": "enabled", "budget_tokens": 16384},
            False,
        ),
        (
            _OPEN_NO_THINKING,
            "claude-opus-4-6",
            {"type": "adaptive"},
            False,
        ),
    ],
    ids=[
        "budget-open-loop",
        "budget-open-loop-fresh-user-text",
        "budget-second-loop-round",
        "budget-thinking-prefix",
        "budget-redacted-thinking-prefix",
        "budget-completed-turn",
        "adaptive-open-loop",
    ],
)
@pytest.mark.parametrize("method", ["chat", "chat_streaming"])
@pytest.mark.asyncio
async def test_thinking_request_shape_for_tool_turns(
    monkeypatch, messages, model, expected_thinking, keeps_temperature, method
):
    thinker = _thinker(monkeypatch)
    if method == "chat_streaming":
        thinker._client.messages.stream = Mock(return_value=_FakeStream())

    await getattr(thinker, method)(
        messages,
        model=model,
        max_tokens=20000,
        temperature=0.2,
        reasoning_effort="high",
    )

    request = (
        thinker._client.messages.create.await_args.kwargs
        if method == "chat"
        else thinker._client.messages.stream.call_args.kwargs
    )
    if expected_thinking is None:
        assert "thinking" not in request
    else:
        assert request["thinking"] == expected_thinking
    assert (request.get("temperature") == 0.2) is keeps_temperature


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


@pytest.mark.parametrize(
    "model",
    [
        "claude-sonnet-4-5",
        "claude-opus-4-1",
        "claude-sonnet-4-20250514",
        "claude-haiku-4-5",
        "claude-3-7-sonnet-20250219",
        "claude-3.7-sonnet-20250219",
        "claude-4",
        "anthropic/claude-sonnet-4-5",
    ],
)
def test_apply_thinking_kwargs_uses_budget_for_earlier_models(model):
    kwargs = {"max_tokens": 20000, "temperature": 0.2}

    anthropic_provider._apply_thinking_kwargs(model, "high", kwargs)

    assert kwargs["thinking"] == {"type": "enabled", "budget_tokens": 16384}
    assert kwargs["max_tokens"] == 20000
    assert "output_config" not in kwargs
    assert "temperature" not in kwargs


@pytest.mark.parametrize(
    "model",
    [
        "claude-opus-4-6",
        "claude-opus-4-7",
        "claude-opus-5-5",
        "anthropic/claude-sonnet-5-5",
        "claude-haiku-5-5",
        "claude-fable-5-2",
    ],
)
def test_apply_thinking_kwargs_uses_adaptive_for_newer_models(model):
    kwargs = {"max_tokens": 4096, "temperature": 0.2}

    anthropic_provider._apply_thinking_kwargs(model, "xhigh", kwargs)

    assert kwargs["thinking"] == {"type": "adaptive"}
    expected_effort = "high" if model == "claude-opus-4-6" else "xhigh"
    assert kwargs["output_config"] == {"effort": expected_effort}
    assert kwargs["max_tokens"] == 4096
    assert "temperature" not in kwargs


def test_apply_thinking_kwargs_ignores_unsupported_model():
    kwargs = {"max_tokens": 4096, "temperature": 0.2}

    anthropic_provider._apply_thinking_kwargs("claude-3-5-haiku-20241022", "high", kwargs)

    assert kwargs == {"max_tokens": 4096, "temperature": 0.2}


def test_apply_thinking_kwargs_defaults_invalid_adaptive_effort_to_medium():
    kwargs = {"max_tokens": 4096, "temperature": 0.2}

    anthropic_provider._apply_thinking_kwargs("claude-opus-4-6", "invalid", kwargs)

    assert kwargs["thinking"] == {"type": "adaptive"}
    assert kwargs["output_config"] == {"effort": "medium"}


@pytest.mark.parametrize("effort", ["xhigh", "max"])
def test_apply_thinking_kwargs_maps_top_efforts_to_high_budget(effort):
    kwargs = {"max_tokens": 20000, "temperature": 0.2}

    anthropic_provider._apply_thinking_kwargs("claude-4", effort, kwargs)

    assert kwargs["thinking"] == {"type": "enabled", "budget_tokens": 16384}
    assert kwargs["max_tokens"] == 20000


@pytest.mark.parametrize("effort", ["none", "OFF", "Disabled"])
def test_apply_thinking_kwargs_ignores_disabled_efforts(effort):
    kwargs = {"max_tokens": 4096, "temperature": 0.2}

    anthropic_provider._apply_thinking_kwargs("claude-4", effort, kwargs)

    assert kwargs == {"max_tokens": 4096, "temperature": 0.2}


def test_parse_response_preserves_thinking_signature_and_redacted_data(monkeypatch):
    thinker = _thinker(monkeypatch)
    response = SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking="analysis", signature="signed"),
            SimpleNamespace(type="redacted_thinking", data="opaque"),
            SimpleNamespace(type="thinking", thinking="unsigned"),
            SimpleNamespace(type="redacted_thinking"),
        ],
        stop_reason="tool_use",
        usage=None,
    )

    parsed = thinker._parse_response(response)

    assert parsed.thinking_blocks == [
        {"type": "thinking", "text": "analysis", "signature": "signed"},
        {"type": "redacted_thinking", "data": "opaque"},
        {"type": "thinking", "text": "unsigned", "signature": None},
        {"type": "redacted_thinking", "data": ""},
    ]


def test_convert_messages_without_content_blocks_keeps_legacy_replay(monkeypatch):
    thinker = _thinker(monkeypatch)
    messages = [
        {
            "role": "assistant",
            "content": "Result",
            "thinking_blocks": [
                {"type": "thinking", "text": "signed thought", "signature": "sig"},
                {"type": "thinking", "text": "unsigned thought"},
                {"type": "redacted_thinking", "data": "opaque"},
            ],
            "tool_calls": [
                {"id": "tool-1", "function": {"name": "lookup", "arguments": {"q": "x"}}}
            ],
        }
    ]

    _, converted = thinker._convert_messages(messages)

    assert converted == [
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "signed thought", "signature": "sig"},
                {"type": "redacted_thinking", "data": "opaque"},
                {"type": "text", "text": "Result"},
                {
                    "type": "tool_use",
                    "id": "tool-1",
                    "name": "lookup",
                    "input": {"q": "x"},
                },
            ],
        }
    ]


@pytest.mark.parametrize("tool_call_kind", ["dict", "object"])
@pytest.mark.parametrize(
    ("arguments", "expected"),
    [
        ('{"query": "a"}', {"query": "a"}),
        ({"query": "a"}, {"query": "a"}),
        (None, {}),
        ("", {}),
        ("not json", {}),
        ('["not", "an", "object"]', {}),
    ],
    ids=["json-string", "dict", "none", "empty", "invalid-json", "non-object-json"],
)
def test_convert_messages_normalizes_openai_tool_arguments(
    monkeypatch, tool_call_kind, arguments, expected
):
    thinker = _thinker(monkeypatch)
    if tool_call_kind == "dict":
        tool_call = {
            "id": "tool-1",
            "function": {"name": "lookup", "arguments": arguments},
        }
    else:
        tool_call = SimpleNamespace(
            id="tool-1",
            function=SimpleNamespace(name="lookup", arguments=arguments),
        )

    _, converted = thinker._convert_messages(
        [{"role": "assistant", "content": "", "tool_calls": [tool_call]}]
    )

    assert converted[0]["content"][0]["input"] == expected


def test_convert_messages_replays_anthropic_content_blocks_in_original_order(monkeypatch):
    thinker = _thinker(monkeypatch)
    messages = [
        {
            "role": "assistant",
            "content": "Result",
            "thinking_blocks": [
                {"type": "thinking", "text": "signed thought", "signature": "sig"},
                {"type": "thinking", "text": "unsigned thought"},
                {"type": "redacted_thinking", "data": "opaque"},
            ],
            "tool_calls": [
                {"id": "tool-1", "function": {"name": "lookup", "arguments": {"q": "x"}}}
            ],
            "content_blocks": [
                {"type": "thinking", "thinking": "first thought", "signature": "sig-1"},
                {"type": "tool_use", "id": "tool-1", "name": "lookup", "input": {"q": "x"}},
                {"type": "redacted_thinking", "data": "opaque"},
                {"type": "thinking", "thinking": "second thought", "signature": "sig-2"},
                {"type": "text", "text": "Result"},
            ],
        }
    ]

    _, converted = thinker._convert_messages(messages)

    assert converted == [
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "first thought", "signature": "sig-1"},
                {
                    "type": "tool_use",
                    "id": "tool-1",
                    "name": "lookup",
                    "input": {"q": "x"},
                },
                {"type": "redacted_thinking", "data": "opaque"},
                {"type": "thinking", "thinking": "second thought", "signature": "sig-2"},
                {"type": "text", "text": "Result"},
            ],
        }
    ]


def test_convert_messages_falls_back_when_content_block_tool_ids_do_not_match(monkeypatch):
    thinker = _thinker(monkeypatch)
    messages = [
        {
            "role": "assistant",
            "content": "Result",
            "thinking_blocks": [{"type": "thinking", "text": "signed thought", "signature": "sig"}],
            "tool_calls": [
                {"id": "tool-current", "function": {"name": "lookup", "arguments": {"q": "y"}}}
            ],
            "content_blocks": [
                {"type": "thinking", "thinking": "stale thought", "signature": "stale-sig"},
                {
                    "type": "tool_use",
                    "id": "tool-stale",
                    "name": "lookup",
                    "input": {"q": "x"},
                },
            ],
        }
    ]

    _, converted = thinker._convert_messages(messages)

    assert converted == [
        {
            "role": "assistant",
            "content": [
                {"type": "thinking", "thinking": "signed thought", "signature": "sig"},
                {"type": "text", "text": "Result"},
                {
                    "type": "tool_use",
                    "id": "tool-current",
                    "name": "lookup",
                    "input": {"q": "y"},
                },
            ],
        }
    ]


def test_convert_messages_without_thinking_blocks_is_unchanged(monkeypatch):
    thinker = _thinker(monkeypatch)

    _, converted = thinker._convert_messages([{"role": "assistant", "content": "Result"}])

    assert converted == [{"role": "assistant", "content": [{"type": "text", "text": "Result"}]}]


@pytest.mark.asyncio
async def test_chat_sends_adaptive_thinking_kwargs(monkeypatch):
    thinker = _thinker(monkeypatch)

    await thinker.chat(
        [{"role": "user", "content": "Hello"}],
        model="claude-opus-4-6",
        max_tokens=8192,
        temperature=0.2,
        reasoning_effort="high",
    )

    kwargs = thinker._client.messages.create.await_args.kwargs
    assert kwargs["thinking"] == {"type": "adaptive"}
    assert kwargs["output_config"] == {"effort": "high"}
    assert kwargs["max_tokens"] == 8192
    assert "temperature" not in kwargs


@pytest.mark.asyncio
async def test_chat_streaming_sends_adaptive_thinking_kwargs(monkeypatch):
    thinker = _thinker(monkeypatch)
    stream = _FakeStream()
    thinker._client.messages.stream = Mock(return_value=stream)

    await thinker.chat_streaming(
        [{"role": "user", "content": "Hello"}],
        model="claude-sonnet-5-5",
        max_tokens=2000,
        temperature=0.2,
        reasoning_effort="max",
    )

    kwargs = thinker._client.messages.stream.call_args.kwargs
    assert kwargs["thinking"] == {"type": "adaptive"}
    assert kwargs["output_config"] == {"effort": "max"}
    assert kwargs["max_tokens"] == 2000
    assert "temperature" not in kwargs


@pytest.mark.asyncio
async def test_chat_sends_fitting_budget_thinking_without_raising_cap(monkeypatch):
    thinker = _thinker(monkeypatch)

    await thinker.chat(
        [{"role": "user", "content": "Hello"}],
        model="claude-sonnet-4-5",
        max_tokens=3000,
        reasoning_effort="low",
    )

    kwargs = thinker._client.messages.create.await_args.kwargs
    assert kwargs["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert kwargs["max_tokens"] == 3000


@pytest.mark.asyncio
async def test_chat_streaming_sends_fitting_budget_thinking_without_raising_cap(monkeypatch):
    thinker = _thinker(monkeypatch)
    stream = _FakeStream()
    thinker._client.messages.stream = Mock(return_value=stream)

    await thinker.chat_streaming(
        [{"role": "user", "content": "Hello"}],
        model="claude-sonnet-4-5",
        max_tokens=3000,
        reasoning_effort="low",
    )

    kwargs = thinker._client.messages.stream.call_args.kwargs
    assert kwargs["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert kwargs["max_tokens"] == 3000


@pytest.mark.asyncio
@pytest.mark.parametrize("method_name", ["chat", "chat_streaming"])
@pytest.mark.parametrize(
    ("max_tokens", "reasoning_effort", "error_text"),
    [
        (2000, "high", "requires a 16384-token thinking budget"),
        (1024, "low", "requires max_tokens greater than 1024"),
    ],
)
async def test_budget_thinking_returns_error_when_cap_cannot_hold_budget(
    monkeypatch, method_name, max_tokens, reasoning_effort, error_text
):
    thinker = _thinker(monkeypatch)
    thinker._client.messages.stream = Mock()

    response = await getattr(thinker, method_name)(
        [{"role": "user", "content": "Hello"}],
        model="claude-sonnet-4-5",
        max_tokens=max_tokens,
        reasoning_effort=reasoning_effort,
    )

    assert response.finish_reason == "error"
    assert error_text in response.content
    assert thinker._client.messages.create.await_count == 0
    thinker._client.messages.stream.assert_not_called()


@pytest.mark.asyncio
async def test_chat_streaming_preserves_thinking_signature_and_redacted_data(monkeypatch):
    thinker = _thinker(monkeypatch)
    final = SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking="analysis", signature="signed"),
            SimpleNamespace(type="redacted_thinking", data="opaque"),
        ],
        stop_reason="tool_use",
        usage=None,
    )
    stream = _FakeStream()
    stream.get_final_message = AsyncMock(return_value=final)
    thinker._client.messages.stream = Mock(return_value=stream)

    response = await thinker.chat_streaming([{"role": "user", "content": "Hello"}])

    assert response.thinking_blocks == [
        {"type": "thinking", "text": "analysis", "signature": "signed"},
        {"type": "redacted_thinking", "data": "opaque"},
    ]
    assert response.content_blocks == [
        {"type": "thinking", "thinking": "analysis", "signature": "signed"},
        {"type": "redacted_thinking", "data": "opaque"},
    ]
