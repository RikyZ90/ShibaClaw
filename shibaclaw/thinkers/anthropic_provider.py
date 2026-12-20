"""Anthropic native provider implementation using the official anthropic SDK."""

import asyncio
import json
import os
import re
from typing import Any

from anthropic import AsyncAnthropic
from loguru import logger

from shibaclaw.thinkers.base import LLMResponse, Thinker, ToolCallRequest


_CLAUDE_SAMPLING_RULE_RE = re.compile(
    r"(?:^|[./])claude-(?:(?:fable|mythos)\b|"
    r"(?:opus|sonnet|haiku)-(\d+)(?:[-.](\d{1,2})(?!\d))?)"
)


def _accepts_sampling_params(model: str) -> bool:
    """Apply Anthropic's API parameter deprecation rule for sampling params.

    Claude 4.7 and later models, plus Claude Fable and Mythos, accept only the
    default sampling values on API versions before 2026-10-21.
    """
    # The 1-2 digit minor plus negative lookahead leaves dated IDs at 4.0/4.1/4.5.
    match = _CLAUDE_SAMPLING_RULE_RE.search(model.lower())
    if match is None:
        return True
    if match.group(1) is None:
        return False
    version = (int(match.group(1)), int(match.group(2) or 0))
    return version < (4, 7)


def _thinking_mode(model: str) -> str | None:
    """Return the supported thinking mode for an Anthropic model ID."""
    normalized = model.lower()
    match = _CLAUDE_SAMPLING_RULE_RE.search(normalized)
    if match is not None:
        if match.group(1) is None:
            return "adaptive"
        version = (int(match.group(1)), int(match.group(2) or 0))
        if version >= (4, 6):
            return "adaptive"
        if version >= (4, 0):
            return "budget"

    if any(marker in normalized for marker in ("claude-3-7", "claude-3.7", "claude-4")):
        return "budget"
    return None


def _tool_input(arguments: Any) -> dict[str, Any]:
    """Return Anthropic's object-shaped tool input from OpenAI arguments."""
    if isinstance(arguments, dict):
        return arguments
    if not isinstance(arguments, str) or not arguments:
        return {}
    try:
        decoded = json.loads(arguments)
    except (TypeError, ValueError):
        return {}
    return decoded if isinstance(decoded, dict) else {}


def _open_tool_turn_lacks_thinking(messages: list[dict[str, Any]]) -> bool:
    """Return whether an open tool loop began without a thinking block."""
    assistant_idx = next(
        (
            idx
            for idx in range(len(messages) - 1, -1, -1)
            if messages[idx].get("role") == "assistant"
        ),
        None,
    )
    if assistant_idx is None:
        return False

    content = messages[assistant_idx].get("content") or []
    if not any(isinstance(block, dict) and block.get("type") == "tool_use" for block in content):
        return False

    # Tool results and any following user text belong to the same assistant turn.
    while assistant_idx > 0:
        run_start = assistant_idx
        has_tool_result = False
        while run_start > 0 and messages[run_start - 1].get("role") == "user":
            run_start -= 1
            user_content = messages[run_start].get("content") or []
            has_tool_result |= any(
                isinstance(block, dict) and block.get("type") == "tool_result"
                for block in user_content
            )
        if not has_tool_result or run_start == 0:
            break
        previous_assistant = run_start - 1
        if messages[previous_assistant].get("role") != "assistant":
            break
        assistant_idx = previous_assistant

    first_content = messages[assistant_idx].get("content") or []
    return not (
        first_content
        and isinstance(first_content[0], dict)
        and first_content[0].get("type") in {"thinking", "redacted_thinking"}
    )


def _apply_thinking_kwargs(
    model: str, reasoning_effort: str | None, kwargs: dict[str, Any]
) -> None:
    """Configure extended thinking parameters for Claude 3.7+ models."""
    if not reasoning_effort:
        return

    effort = str(reasoning_effort).lower()
    if effort in {"none", "off", "disabled"}:
        return

    mode = _thinking_mode(model)
    if mode == "budget":
        if _open_tool_turn_lacks_thinking(kwargs.get("messages", [])):
            # Manual thinking cannot be enabled midway through an open assistant turn.
            logger.warning("Disabling thinking for the remainder of a resumed Anthropic tool turn")
            return
        budget_map = {
            "low": 2048,
            "medium": 4096,
            "high": 16384,
            "xhigh": 16384,
            "max": 16384,
        }
        budget = budget_map.get(effort, 4096)
        max_tokens = kwargs.get("max_tokens", 4096)
        if max_tokens <= 1024:
            raise ValueError(
                "Anthropic budget thinking requires max_tokens greater than 1024 "
                f"(got {max_tokens})"
            )
        if budget >= max_tokens:
            raise ValueError(
                f"Anthropic reasoning_effort={effort!r} requires a {budget}-token "
                f"thinking budget below max_tokens={max_tokens}; increase max_tokens "
                "or lower reasoning_effort"
            )
        kwargs["thinking"] = {"type": "enabled", "budget_tokens": budget}
    elif mode == "adaptive":
        if effort not in {"low", "medium", "high", "xhigh", "max"}:
            effort = "medium"
        elif effort == "xhigh" and _accepts_sampling_params(model):
            # xhigh starts with Claude 4.7, the same cut-off as the sampling rule.
            effort = "high"
        kwargs["thinking"] = {"type": "adaptive"}
        kwargs["output_config"] = {"effort": effort}

    if mode is not None:
        kwargs.pop("temperature", None)


class AnthropicThinker(Thinker):
    """
    Thinker using the native anthropic SDK for claude-* models.
    Supports prompt caching, unified tool formats, and advanced Anthropic features.
    """

    def __init__(
        self,
        api_key: str | None = None,
        api_base: str | None = None,
        default_model: str = "claude-3-7-sonnet-20250219",
        extra_headers: dict[str, str] | None = None,
    ):
        super().__init__(api_key, api_base)
        self.default_model = default_model

        resolved_key = api_key or os.environ.get("ANTHROPIC_API_KEY")
        self._claude_oauth = False
        headers = dict(extra_headers or {})
        if resolved_key:
            self._client = AsyncAnthropic(
                api_key=resolved_key,
                base_url=api_base or None,
                default_headers=extra_headers,
            )
        else:
            from shibaclaw.cli.subscription_oauth import claude_access_token

            token = claude_access_token()
            self._claude_oauth = bool(token)
            headers["anthropic-beta"] = "oauth-2025-04-20"
            headers.setdefault("User-Agent", "claude-cli/2.1.207 (external, cli)")
            self._client = AsyncAnthropic(
                api_key=None,
                auth_token=token,
                base_url=api_base or None,
                default_headers=headers,
                max_retries=0,
            )

    def _refresh_claude_oauth(self) -> None:
        if not self._claude_oauth:
            return
        from shibaclaw.cli.subscription_oauth import claude_access_token

        token = claude_access_token()
        if token:
            self._client.auth_token = token

    def _convert_messages(self, messages: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]]]:
        """Convert standard messages to Anthropic's format and extract system prompt."""
        system_prompt = ""
        anthropic_messages = []

        for idx, msg in enumerate(messages):
            role = msg.get("role")
            content = msg.get("content")

            if role == "system":
                # Anthropic handles system prompt at the top level
                if isinstance(content, str):
                    system_prompt += content + "\n\n"
                elif isinstance(content, list):
                    for blk in content:
                        if isinstance(blk, dict) and blk.get("type") == "text":
                            system_prompt += blk.get("text", "") + "\n\n"
                        elif isinstance(blk, str):
                            system_prompt += blk + "\n\n"

            elif role == "user":
                if isinstance(content, str):
                    anthropic_messages.append(
                        {"role": "user", "content": [{"type": "text", "text": content}]}
                    )
                elif isinstance(content, list):
                    # Extract image blocks assuming formatting is standard
                    new_content = []
                    for blk in content:
                        if isinstance(blk, dict):
                            if blk.get("type") == "text":
                                new_content.append({"type": "text", "text": blk.get("text", "")})
                            elif blk.get("type") == "image_url":
                                url = blk.get("image_url", {}).get("url", "")
                                if url.startswith("data:image"):
                                    # Assuming standard base64 data uri format
                                    meta, b64 = url.split(",", 1)
                                    mime = meta.split(":")[1].split(";")[0]
                                    new_content.append(
                                        {
                                            "type": "image",
                                            "source": {
                                                "type": "base64",
                                                "media_type": mime,
                                                "data": b64,
                                            },
                                        }
                                    )
                            else:
                                new_content.append(blk)
                        elif isinstance(blk, str):
                            new_content.append({"type": "text", "text": blk})
                    anthropic_messages.append({"role": "user", "content": new_content})

            elif role == "assistant":
                content_blocks = msg.get("content_blocks")
                tool_calls = msg.get("tool_calls", [])
                content_block_tool_ids = [
                    blk.get("id")
                    for blk in content_blocks or []
                    if isinstance(blk, dict) and blk.get("type") == "tool_use"
                ]
                tool_call_ids = [
                    tc.get("id") if isinstance(tc, dict) else getattr(tc, "id", None)
                    for tc in tool_calls
                ]
                if content_blocks and content_block_tool_ids == tool_call_ids:
                    new_content = [
                        dict(blk)
                        for blk in content_blocks
                        if not (blk.get("type") == "text" and not blk.get("text"))
                        and not (blk.get("type") == "thinking" and not blk.get("signature"))
                    ]
                else:
                    new_content = []
                    for blk in msg.get("thinking_blocks") or []:
                        if blk.get("type") == "thinking" and blk.get("signature"):
                            new_content.append(
                                {
                                    "type": "thinking",
                                    "thinking": blk.get("text", ""),
                                    "signature": blk["signature"],
                                }
                            )
                        elif blk.get("type") == "redacted_thinking":
                            new_content.append(
                                {"type": "redacted_thinking", "data": blk.get("data", "")}
                            )
                    if isinstance(content, str) and content:
                        new_content.append({"type": "text", "text": content})

                    for tc in tool_calls:
                        new_content.append(
                            {
                                "type": "tool_use",
                                "id": getattr(tc, "id", None) or tc.get("id"),
                                "name": tc["function"]["name"]
                                if isinstance(tc, dict)
                                else tc.function.name,
                                "input": _tool_input(
                                    getattr(tc.function, "arguments", None)
                                    if not isinstance(tc, dict)
                                    else tc["function"].get("arguments")
                                ),
                            }
                        )
                if new_content:
                    anthropic_messages.append({"role": "assistant", "content": new_content})

            elif role == "tool":
                result = str(content) if not isinstance(content, str) else content
                anthropic_messages.append(
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_result",
                                "tool_use_id": msg.get("tool_call_id"),
                                "content": result,
                            }
                        ],
                    }
                )

        return system_prompt.strip(), anthropic_messages

    def _convert_tools(self, tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Convert OpenAI tool schema to Anthropic tool schema."""
        anthropic_tools = []
        for t in tools:
            fn = t.get("function")
            if fn:
                anthropic_tools.append(
                    {
                        "name": fn.get("name"),
                        "description": fn.get("description", ""),
                        "input_schema": fn.get("parameters", {"type": "object", "properties": {}}),
                    }
                )
        return anthropic_tools

    async def get_available_models(self) -> list[dict[str, Any]]:
        try:
            self._refresh_claude_oauth()
            res = await asyncio.wait_for(self._client.models.list(), timeout=8.0)
            models = []
            for model in res.data:
                entry: dict[str, Any] = {"id": model.id, "name": model.display_name or model.id}
                for field in (
                    "reasoning_efforts",
                    "supported_reasoning_efforts",
                    "supported_reasoning_levels",
                    "reasoning_levels",
                ):
                    levels = getattr(model, field, None)
                    if levels is not None:
                        entry[field] = levels
                models.append(entry)
            return models
        except Exception as e:
            logger.error("Failed to fetch models from Anthropic: {}", e)
            return []

    async def chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
    ) -> LLMResponse:
        self._refresh_claude_oauth()
        model = self._strip_provider_prefix(model or self.default_model, "anthropic")
        system_prompt, anthropic_messages = self._convert_messages(messages)

        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max(1, max_tokens),
            "messages": anthropic_messages,
        }
        if _accepts_sampling_params(model):
            kwargs["temperature"] = temperature

        if system_prompt:
            kwargs["system"] = [
                {"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}
            ]

        if tools:
            kwargs["tools"] = self._convert_tools(tools)

        try:
            if reasoning_effort:
                _apply_thinking_kwargs(model, reasoning_effort, kwargs)
            response = await self._client.messages.create(**kwargs)
            return self._parse_response(response)
        except Exception as e:
            return LLMResponse(content=f"Error calling Anthropic: {e}", finish_reason="error")

    def _parse_response(self, response: Any) -> LLMResponse:
        content_text = ""
        tool_calls = []
        thinking_blocks = []
        content_blocks = []

        for blk in response.content:
            if blk.type == "text":
                content_text += blk.text
                content_blocks.append({"type": "text", "text": blk.text})
            elif blk.type == "tool_use":
                tool_calls.append(ToolCallRequest(id=blk.id, name=blk.name, arguments=blk.input))
                content_blocks.append(
                    {"type": "tool_use", "id": blk.id, "name": blk.name, "input": blk.input}
                )
            elif blk.type == "thinking":
                thinking_blocks.append(
                    {
                        "type": "thinking",
                        "text": getattr(blk, "thinking", ""),
                        "signature": getattr(blk, "signature", None),
                    }
                )
                content_blocks.append(
                    {
                        "type": "thinking",
                        "thinking": getattr(blk, "thinking", ""),
                        "signature": getattr(blk, "signature", None),
                    }
                )
            elif blk.type == "redacted_thinking":
                thinking_blocks.append(
                    {"type": "redacted_thinking", "data": getattr(blk, "data", "")}
                )
                content_blocks.append(
                    {"type": "redacted_thinking", "data": getattr(blk, "data", "")}
                )

        u = getattr(response, "usage", None)
        usage_data = {}
        if u:
            usage_data = {
                "prompt_tokens": getattr(u, "input_tokens", 0),
                "completion_tokens": getattr(u, "output_tokens", 0),
                "total_tokens": getattr(u, "input_tokens", 0) + getattr(u, "output_tokens", 0),
            }

        return LLMResponse(
            content=content_text or None,
            tool_calls=tool_calls,
            usage=usage_data,
            thinking_blocks=thinking_blocks if thinking_blocks else None,
            content_blocks=content_blocks if content_blocks else None,
            finish_reason=response.stop_reason or "stop",
        )

    def get_default_model(self) -> str:
        return self.default_model

    async def chat_streaming(
        self,
        messages: list[dict[str, Any]],
        on_token: Any = None,
        tools: list[dict[str, Any]] | None = None,
        model: str | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
    ) -> LLMResponse:
        """Stream Anthropic response, calling on_token for each text delta."""
        self._refresh_claude_oauth()
        model = self._strip_provider_prefix(model or self.default_model, "anthropic")
        system_prompt, anthropic_messages = self._convert_messages(messages)

        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max(1, max_tokens),
            "messages": anthropic_messages,
        }
        if _accepts_sampling_params(model):
            kwargs["temperature"] = temperature

        if system_prompt:
            kwargs["system"] = [
                {"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}
            ]

        if tools:
            kwargs["tools"] = self._convert_tools(tools)

        try:
            if reasoning_effort:
                _apply_thinking_kwargs(model, reasoning_effort, kwargs)
            async with self._client.messages.stream(**kwargs) as stream:
                async for event in stream:
                    if event.type == "content_block_delta":
                        delta = event.delta
                        if hasattr(delta, "text") and delta.text:
                            if on_token:
                                await on_token(delta.text)
                        elif hasattr(delta, "thinking") and delta.thinking:
                            pass  # thinking deltas handled by on_progress in agent loop

                final = await stream.get_final_message()
            return self._parse_response(final)
        except Exception as e:
            return LLMResponse(content=f"Error calling Anthropic: {e}", finish_reason="error")
