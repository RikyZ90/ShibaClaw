"""Characterization: agent turn pipeline (tool call → result → final reply)."""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from shibaclaw.agent.loop import ShibaBrain
from shibaclaw.bus.events import InboundMessage
from shibaclaw.config.schema import ExecToolConfig, WebSearchConfig
from shibaclaw.thinkers.anthropic_provider import AnthropicThinker
from shibaclaw.thinkers.base import LLMResponse, ToolCallRequest


def _brain(tmp_path: Path, provider: MagicMock | None = None) -> ShibaBrain:
    with patch("shibaclaw.agent.loop.asyncio.create_task"):
        brain = ShibaBrain(
            bus=MagicMock(),
            provider=provider or MagicMock(),
            workspace=tmp_path,
            web_search_config=WebSearchConfig(enabled=False),
            exec_config=ExecToolConfig(enabled=False),
        )
    brain.mcp = MagicMock()
    brain.mcp.connect = AsyncMock()
    brain.mcp.close = AsyncMock()
    brain.memory_consolidator.maybe_consolidate_by_tokens = AsyncMock()
    return brain


class _FakeAnthropicProvider(AnthropicThinker):
    """Capture Anthropic-shaped requests without making an SDK call."""

    def __init__(self, responses: list[object]):
        self.responses = responses
        self.requests: list[dict] = []

    def get_default_model(self) -> str:
        return "claude-test"

    async def chat_with_retry_streaming(self, messages, **kwargs):
        system, converted = self._convert_messages(messages)
        self.requests.append({"system": system, "messages": deepcopy(converted)})
        response = self.responses.pop(0)
        if isinstance(response, LLMResponse):
            return response
        return self._parse_response(response)


@pytest.mark.asyncio
async def test_anthropic_tool_round_trip_preserves_signed_prefix_and_block_order(tmp_path: Path):
    ordered_blocks = [
        {"type": "thinking", "thinking": "plan", "signature": "sig-1"},
        {"type": "tool_use", "id": "call_1", "name": "web_search", "input": {"query": "a"}},
        {"type": "thinking", "thinking": "refine", "signature": "sig-2"},
        {"type": "tool_use", "id": "call_2", "name": "web_fetch", "input": {"url": "b"}},
    ]
    tool_response = SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking="plan", signature="sig-1"),
            SimpleNamespace(
                type="tool_use", id="call_1", name="web_search", input={"query": "a"}
            ),
            SimpleNamespace(type="thinking", thinking="refine", signature="sig-2"),
            SimpleNamespace(
                type="tool_use", id="call_2", name="web_fetch", input={"url": "b"}
            ),
        ],
        stop_reason="tool_use",
        usage=None,
    )
    provider = _FakeAnthropicProvider(
        [tool_response, LLMResponse(content="done", finish_reason="end_turn")]
    )
    brain = _brain(tmp_path, provider=provider)
    brain.tools.execute = AsyncMock(side_effect=["result a", "result b"])
    brain.tools.get_definitions = MagicMock(
        return_value=[
            {"type": "function", "function": {"name": "web_search"}},
            {"type": "function", "function": {"name": "web_fetch"}},
        ]
    )
    brain.context.build_static_prompt = MagicMock(return_value="STATIC")
    brain.context.build_runtime_block = MagicMock(
        side_effect=lambda **kwargs: f"LIVE iteration={kwargs['iteration']}"
    )
    brain._resolve_provider_for_model = MagicMock(return_value=provider)

    content, _, history = await brain._run_agent_loop(
        [{"role": "system", "content": "placeholder"}, {"role": "user", "content": "go"}],
        channel="cli",
        chat_id="direct",
        model="claude-test",
        metadata={"is_allowlisted": True},
    )

    assert content == "done"
    assert len(provider.requests) == 2
    first, second = provider.requests
    assert second["system"] == first["system"]
    expected_prefix = first["messages"] + [{"role": "assistant", "content": ordered_blocks}]
    assert second["messages"][: len(expected_prefix)] == expected_prefix
    replayed_results = second["messages"][len(expected_prefix) :]
    assert [message["content"][0]["tool_use_id"] for message in replayed_results] == [
        "call_1",
        "call_2",
    ]
    assert "result a" in replayed_results[0]["content"][0]["content"]
    assert "result b" in replayed_results[1]["content"][0]["content"]
    stored_tool_turn = next(message for message in history if message.get("tool_calls"))
    assert stored_tool_turn["content_blocks"] == ordered_blocks


async def _seed_interleaved_checkpoint(tmp_path: Path):
    ordered_blocks = [
        {"type": "thinking", "thinking": "plan", "signature": "sig-1"},
        {"type": "tool_use", "id": "call_1", "name": "web_search", "input": {"query": "a"}},
        {"type": "thinking", "thinking": "refine", "signature": "sig-2"},
        {"type": "tool_use", "id": "call_2", "name": "web_fetch", "input": {"url": "b"}},
    ]
    tool_response = SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking="plan", signature="sig-1"),
            SimpleNamespace(type="tool_use", id="call_1", name="web_search", input={"query": "a"}),
            SimpleNamespace(type="thinking", thinking="refine", signature="sig-2"),
            SimpleNamespace(type="tool_use", id="call_2", name="web_fetch", input={"url": "b"}),
        ],
        stop_reason="tool_use",
        usage=None,
    )
    first_provider = _FakeAnthropicProvider([tool_response])
    execute = AsyncMock(side_effect=["result a", "result b"])
    tool_definitions = [
        {"type": "function", "function": {"name": "web_search"}},
        {"type": "function", "function": {"name": "web_fetch"}},
    ]

    first_brain = _brain(tmp_path, provider=first_provider)
    first_brain.max_iterations = 1
    first_brain.tools.execute = execute
    first_brain.tools.get_definitions = MagicMock(return_value=tool_definitions)
    first_brain.context.build_static_prompt = MagicMock(return_value="STATIC original")
    first_brain.context.build_runtime_block = MagicMock(return_value="LIVE original")
    first_brain._resolve_provider_for_model = MagicMock(return_value=first_provider)

    await first_brain._run_agent_loop(
        [{"role": "system", "content": "placeholder"}, {"role": "user", "content": "go"}],
        channel="cli",
        chat_id="direct",
        model="claude-test",
        session_key="cli:resume",
        metadata={"is_allowlisted": True},
    )

    return ordered_blocks, first_provider, execute, tool_definitions


def _assert_replayed_tool_results(messages):
    replayed_results = [
        message
        for message in messages
        if message["role"] == "user"
        and message.get("content")
        and message["content"][0].get("type") == "tool_result"
    ]
    assert [message["content"][0]["tool_use_id"] for message in replayed_results] == [
        "call_1",
        "call_2",
    ]
    assert "result a" in replayed_results[0]["content"][0]["content"]
    assert "result b" in replayed_results[1]["content"][0]["content"]


@pytest.mark.asyncio
async def test_anthropic_checkpoint_resume_strips_thinking_and_keeps_tool_pairs(tmp_path: Path):
    _ordered_blocks, first_provider, execute, tool_definitions = await _seed_interleaved_checkpoint(
        tmp_path
    )

    resumed_provider = _FakeAnthropicProvider(
        [LLMResponse(content="done after resume", finish_reason="end_turn")]
    )
    resumed_brain = _brain(tmp_path, provider=resumed_provider)
    resumed_brain.tools.execute = execute
    resumed_brain.tools.get_definitions = MagicMock(return_value=tool_definitions)
    resumed_brain.context.build_static_prompt = MagicMock(return_value="STATIC original")
    resumed_brain.context.build_runtime_block = MagicMock(return_value="LIVE original")
    resumed_brain._resolve_provider_for_model = MagicMock(return_value=resumed_provider)

    content, _, _ = await resumed_brain._run_agent_loop(
        [{"role": "system", "content": "placeholder"}, {"role": "user", "content": "go"}],
        channel="cli",
        chat_id="direct",
        model="claude-test",
        session_key="cli:resume",
        metadata={"is_allowlisted": True},
    )

    assert content == "done after resume"
    assert len(first_provider.requests) == len(resumed_provider.requests) == 1
    resumed_request = resumed_provider.requests[0]

    replayed_assistant = next(
        message for message in resumed_request["messages"] if message["role"] == "assistant"
    )
    assert [block["type"] for block in replayed_assistant["content"]] == [
        "tool_use",
        "tool_use",
    ]
    assert [block["id"] for block in replayed_assistant["content"]] == ["call_1", "call_2"]
    assert all(
        block["type"] not in {"thinking", "redacted_thinking"}
        for block in replayed_assistant["content"]
    )
    _assert_replayed_tool_results(resumed_request["messages"])
    assert execute.await_count == 2
    assert [awaited.args for awaited in execute.await_args_list] == [
        ("web_search", {"query": "a"}),
        ("web_fetch", {"url": "b"}),
    ]


@pytest.mark.asyncio
async def test_anthropic_checkpoint_resume_strips_old_format_blocks(tmp_path: Path):
    ordered_blocks, _, execute, tool_definitions = await _seed_interleaved_checkpoint(tmp_path)
    checkpoint_file = tmp_path / "memory" / "checkpoints" / "cli_resume.json"
    checkpoint = json.loads(checkpoint_file.read_text(encoding="utf-8"))
    for message in checkpoint["messages"]:
        if message.get("role") == "assistant":
            redacted = {"type": "redacted_thinking", "data": "opaque"}
            message["thinking_blocks"] = [
                {"type": "thinking", "text": "plan", "signature": "sig-1"},
                {"type": "thinking", "text": "refine", "signature": "sig-2"},
                redacted,
            ]
            message["content_blocks"] = [redacted, *ordered_blocks]
    checkpoint_file.write_text(json.dumps(checkpoint), encoding="utf-8")

    resumed_provider = _FakeAnthropicProvider(
        [LLMResponse(content="done after resume", finish_reason="end_turn")]
    )
    resumed_brain = _brain(tmp_path, provider=resumed_provider)
    resumed_brain.tools.execute = execute
    resumed_brain.tools.get_definitions = MagicMock(return_value=tool_definitions)
    resumed_brain.context.build_static_prompt = MagicMock(return_value="STATIC original")
    resumed_brain.context.build_runtime_block = MagicMock(return_value="LIVE original")
    resumed_brain._resolve_provider_for_model = MagicMock(return_value=resumed_provider)

    await resumed_brain._run_agent_loop(
        [{"role": "system", "content": "placeholder"}, {"role": "user", "content": "next"}],
        channel="cli",
        chat_id="direct",
        model="claude-test",
        session_key="cli:resume",
        metadata={"is_allowlisted": True},
    )

    replayed_assistant = next(
        message
        for message in resumed_provider.requests[0]["messages"]
        if message["role"] == "assistant"
    )
    assert [block["type"] for block in replayed_assistant["content"]] == [
        "tool_use",
        "tool_use",
    ]
    _assert_replayed_tool_results(resumed_provider.requests[0]["messages"])
    assert execute.await_count == 2


@pytest.mark.parametrize(
    "checkpoint_messages",
    [
        {"role": "user"},
        [None, "message", 3],
        [None, {"role": "user", "content": "go"}],
    ],
)
@pytest.mark.asyncio
async def test_checkpoint_unusable_by_loop_starts_fresh_with_new_user_message(
    tmp_path: Path, checkpoint_messages: object
):
    checkpoint_dir = tmp_path / "memory" / "checkpoints"
    checkpoint_dir.mkdir(parents=True)
    (checkpoint_dir / "cli_resume.json").write_text(
        json.dumps({"messages": checkpoint_messages}), encoding="utf-8"
    )
    provider = _FakeAnthropicProvider(
        [LLMResponse(content="fresh response", finish_reason="end_turn")]
    )
    brain = _brain(tmp_path, provider=provider)
    brain.tools.get_definitions = MagicMock(return_value=[])
    brain.context.build_static_prompt = MagicMock(return_value="STATIC")
    brain.context.build_runtime_block = MagicMock(return_value="LIVE")
    brain._resolve_provider_for_model = MagicMock(return_value=provider)

    content, _, _ = await brain._run_agent_loop(
        [
            {"role": "system", "content": "placeholder"},
            {"role": "user", "content": "new user message"},
        ],
        channel="cli",
        chat_id="direct",
        model="claude-test",
        session_key="cli:resume",
        metadata={"is_allowlisted": True},
    )

    assert content == "fresh response"
    assert provider.requests[0]["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "new user message"}]}
    ]


@pytest.mark.asyncio
async def test_run_agent_loop_tool_then_final_reply(tmp_path: Path):
    provider = MagicMock()
    tool_response = LLMResponse(
        content="looking up",
        tool_calls=[
            ToolCallRequest(id="call_1", name="web_search", arguments={"query": "weather"})
        ],
        finish_reason="tool_calls",
        reasoning_details=[{"type": "reasoning.encrypted", "data": "sig1"}],
    )
    final_response = LLMResponse(
        content="It is sunny.",
        finish_reason="stop",
        reasoning_details=[{"type": "reasoning.encrypted", "data": "sig2"}],
    )
    provider.chat_with_retry_streaming = AsyncMock(side_effect=[tool_response, final_response])
    provider.get_default_model = MagicMock(return_value="test-model")

    brain = _brain(tmp_path, provider=provider)
    brain.tools.execute = AsyncMock(return_value="sunny, 22C")
    brain.tools.get_definitions = MagicMock(
        return_value=[
            {"type": "function", "function": {"name": "web_search"}},
            {"type": "function", "function": {"name": "exec"}},
        ]
    )
    brain.context.build_static_prompt = MagicMock(return_value="STATIC")
    brain.context.build_runtime_block = MagicMock(return_value="LIVE")
    brain._resolve_provider_for_model = MagicMock(return_value=provider)

    messages = [{"role": "system", "content": "placeholder"}, {"role": "user", "content": "weather?"}]
    content, tools_used, all_msgs = await brain._run_agent_loop(
        messages,
        channel="cli",
        chat_id="direct",
        session_key="cli:direct",
        metadata={"is_allowlisted": True},
        model="test-model",
    )

    assert content == "It is sunny."
    assert tools_used == ["web_search"]
    assert provider.chat_with_retry_streaming.await_count == 2
    brain.tools.execute.assert_awaited_once_with("web_search", {"query": "weather"})
    assistant_with_tools = next(m for m in all_msgs if m.get("tool_calls"))
    assert assistant_with_tools["reasoning_details"] == [
        {"type": "reasoning.encrypted", "data": "sig1"}
    ]
    final_assistant = [m for m in all_msgs if m.get("role") == "assistant" and not m.get("tool_calls")][-1]
    assert final_assistant["reasoning_details"] == [
        {"type": "reasoning.encrypted", "data": "sig2"}
    ]
    tool_msg = next(m for m in all_msgs if m.get("role") == "tool")
    assert "sunny" in tool_msg["content"]


@pytest.mark.asyncio
async def test_run_agent_loop_blocks_non_allowlisted_tool(tmp_path: Path):
    provider = MagicMock()
    tool_response = LLMResponse(
        content=None,
        tool_calls=[ToolCallRequest(id="c1", name="exec", arguments={"command": "ls"})],
        finish_reason="tool_calls",
    )
    final_response = LLMResponse(content="denied path handled", finish_reason="stop")
    provider.chat_with_retry_streaming = AsyncMock(side_effect=[tool_response, final_response])
    provider.get_default_model = MagicMock(return_value="test-model")

    brain = _brain(tmp_path, provider=provider)
    brain.tools.execute = AsyncMock(return_value="should-not-run")
    brain.tools.get_definitions = MagicMock(
        return_value=[
            {"type": "function", "function": {"name": "web_search"}},
            {"type": "function", "function": {"name": "exec"}},
        ]
    )
    brain.context.build_static_prompt = MagicMock(return_value="STATIC")
    brain.context.build_runtime_block = MagicMock(return_value="LIVE")
    brain._resolve_provider_for_model = MagicMock(return_value=provider)

    messages = [{"role": "system", "content": "x"}, {"role": "user", "content": "run ls"}]
    content, tools_used, all_msgs = await brain._run_agent_loop(
        messages,
        channel="telegram",
        chat_id="99",
        session_key="telegram:99",
        metadata={"is_allowlisted": False},
        model="test-model",
    )

    assert content == "denied path handled"
    assert tools_used == ["exec"]
    brain.tools.execute.assert_not_awaited()
    tool_msg = next(m for m in all_msgs if m.get("role") == "tool")
    assert "allowlist-only" in tool_msg["content"]


@pytest.mark.asyncio
async def test_process_direct_and_dispatch_share_process_message(tmp_path: Path):
    from shibaclaw.bus.events import OutboundMessage

    provider = MagicMock()
    provider.get_default_model = MagicMock(return_value="test-model")
    brain = _brain(tmp_path, provider=provider)
    brain.bus.publish_outbound = AsyncMock()
    expected = OutboundMessage(channel="webui", chat_id="abc", content="ok")
    brain._process_message = AsyncMock(return_value=expected)

    direct = await brain.process_direct(
        "hello",
        session_key="webui:abc",
        channel="webui",
        chat_id="abc",
        metadata={"is_allowlisted": True},
    )
    assert direct is expected
    brain.mcp.connect.assert_awaited()
    assert brain._process_message.await_args.kwargs["session_key"] == "webui:abc"
    inbound = brain._process_message.await_args.args[0]
    assert isinstance(inbound, InboundMessage)
    assert inbound.content == "hello"
    assert inbound.channel == "webui"

    brain._process_message.reset_mock()
    msg = InboundMessage(channel="telegram", sender_id="1", chat_id="1", content="hi")
    await brain._dispatch(msg)
    brain._process_message.assert_awaited_once()
    assert brain._process_message.await_args.args[0] is msg
    brain.bus.publish_outbound.assert_awaited_once_with(expected)


@pytest.mark.asyncio
async def test_process_direct_help_command(tmp_path: Path):
    provider = MagicMock()
    provider.get_default_model = MagicMock(return_value="test-model")
    brain = _brain(tmp_path, provider=provider)

    out = await brain.process_direct("/help", session_key="cli:direct", channel="cli")
    assert out is not None
    assert "/new" in out.content
    assert "/help" in out.content
