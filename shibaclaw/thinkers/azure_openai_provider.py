"""Azure OpenAI Chat Completions and Responses provider implementation."""

from __future__ import annotations

import json
import uuid
from typing import Any
from urllib.parse import urljoin

import httpx
import json_repair

from shibaclaw.thinkers.base import LLMResponse, Thinker, ToolCallRequest
from shibaclaw.thinkers.openai_codex_provider import (
    _convert_messages,
    _convert_tools,
    _iter_sse,
    _map_finish_reason,
)
from shibaclaw.thinkers.registry import normalize_model_reasoning_effort

_AZURE_MSG_KEYS = frozenset({"role", "content", "tool_calls", "tool_call_id", "name"})
_RESPONSES_API_TOOL_DEPLOYMENTS = ("gpt-6.2-sol",)


class AzureOpenAIThinker(Thinker):
    """
    Azure OpenAI thinker with API version 2024-10-21 compliance.

    Features:
    - Hardcoded API version 2024-10-21
    - Uses model field as Azure deployment name in URL path
    - Routes tool calls for selected deployments through the v1 Responses API
    - Uses api-key header instead of Authorization Bearer
    - Uses max_completion_tokens instead of max_tokens
    - Direct HTTP calls, bypasses LiteLLM
    """

    def __init__(
        self,
        api_key: str = "",
        api_base: str = "",
        default_model: str = "gpt-5.2-chat",
        extra_headers: dict[str, str] | None = None,
    ):
        super().__init__(api_key, api_base)
        self.default_model = default_model
        self.extra_headers = extra_headers or {}
        self.api_version = "2024-10-21"

        # Validate required parameters
        if not api_key:
            raise ValueError("Azure OpenAI api_key is required")
        if not api_base:
            raise ValueError("Azure OpenAI api_base is required")

        # Ensure api_base ends with /
        if not api_base.endswith("/"):
            api_base += "/"
        self.api_base = api_base

    def _build_chat_url(self, deployment_name: str) -> str:
        """Build the Azure OpenAI chat completions URL."""
        # Azure OpenAI URL format:
        # https://{resource}.openai.azure.com/openai/deployments/{deployment}/chat/completions?api-version={version}
        base_url = self.api_base
        if not base_url.endswith("/"):
            base_url += "/"

        url = urljoin(base_url, f"openai/deployments/{deployment_name}/chat/completions")
        return f"{url}?api-version={self.api_version}"

    def _build_responses_url(self) -> str:
        """Build the Azure OpenAI v1 Responses URL."""
        return urljoin(self.api_base, "openai/v1/responses")

    def _build_headers(self) -> dict[str, str]:
        """Build headers for Azure OpenAI API with api-key header."""
        return {
            "Content-Type": "application/json",
            "api-key": self.api_key,  # Azure OpenAI uses api-key header, not Authorization
            "x-session-affinity": uuid.uuid4().hex,  # For cache locality
            **self.extra_headers,
        }

    @staticmethod
    def _supports_temperature(
        deployment_name: str,
        reasoning_effort: str | None = None,
    ) -> bool:
        """Return True when temperature is likely supported for this deployment."""
        if reasoning_effort:
            return False
        name = deployment_name.lower()
        return not any(token in name for token in ("gpt-5", "gpt-6", "o1", "o3", "o4"))

    def _prepare_request_payload(
        self,
        deployment_name: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        max_tokens: int = 4096,
        temperature: float = 0.7,
        reasoning_effort: str | None = None,
        tool_choice: str | dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Prepare the request payload with Azure OpenAI 2024-10-21 compliance."""
        reasoning_effort = normalize_model_reasoning_effort(
            deployment_name,
            reasoning_effort,
            "azure_openai",
            api="chat_completions",
            tools=bool(tools),
        )
        payload: dict[str, Any] = {
            "messages": self._sanitize_request_messages(
                self._sanitize_empty_content(messages),
                _AZURE_MSG_KEYS,
            ),
            "max_completion_tokens": max(
                1, max_tokens
            ),  # Azure API 2024-10-21 uses max_completion_tokens
        }

        if self._supports_temperature(deployment_name, reasoning_effort):
            payload["temperature"] = temperature

        if reasoning_effort:
            payload["reasoning_effort"] = reasoning_effort

        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = tool_choice or "auto"

        return payload

    @staticmethod
    def _uses_responses_api(
        deployment_name: str,
        tools: list[dict[str, Any]] | None,
    ) -> bool:
        """Return whether this tool request needs Azure's Responses API."""
        name = deployment_name.lower()
        return bool(tools) and any(
            token in name for token in _RESPONSES_API_TOOL_DEPLOYMENTS
        )

    @staticmethod
    def _convert_responses_tool_choice(
        tool_choice: str | dict[str, Any] | None,
    ) -> str | dict[str, Any]:
        """Convert a Chat Completions named-function choice to Responses format."""
        if not tool_choice:
            return "auto"
        if isinstance(tool_choice, dict) and tool_choice.get("type") == "function":
            function = tool_choice.get("function")
            if isinstance(function, dict) and function.get("name"):
                return {"type": "function", "name": function["name"]}
        return tool_choice

    def _prepare_responses_payload(
        self,
        deployment_name: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int,
        reasoning_effort: str | None,
        tool_choice: str | dict[str, Any] | None,
        *,
        stream: bool = False,
    ) -> dict[str, Any]:
        """Prepare an Azure OpenAI Responses API request."""
        reasoning_effort = normalize_model_reasoning_effort(
            deployment_name,
            reasoning_effort,
            "azure_openai",
            api="responses",
            tools=True,
        )
        _, input_items = _convert_messages(messages)
        instructions = "\n\n".join(
            message["content"]
            for message in messages
            if message.get("role") == "system"
            and isinstance(message.get("content"), str)
            and message["content"]
        )
        for item in input_items:
            if item.get("type") in {"function_call", "message"}:
                item.pop("id", None)
                item.pop("status", None)
        payload: dict[str, Any] = {
            "model": deployment_name,
            "input": input_items,
            "instructions": instructions,
            "tools": _convert_tools(tools),
            "tool_choice": self._convert_responses_tool_choice(tool_choice),
            "max_output_tokens": max(1, max_tokens),
            "store": False,
        }
        if reasoning_effort:
            payload["reasoning"] = {"effort": reasoning_effort}
        if stream:
            payload["stream"] = True
        return payload

    async def _chat_responses(
        self,
        deployment_name: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        max_tokens: int,
        reasoning_effort: str | None,
        tool_choice: str | dict[str, Any] | None,
    ) -> LLMResponse:
        url = self._build_responses_url()
        payload = self._prepare_responses_payload(
            deployment_name,
            messages,
            tools,
            max_tokens,
            reasoning_effort,
            tool_choice,
        )
        try:
            async with httpx.AsyncClient(timeout=60.0, verify=True) as client:
                response = await client.post(
                    url,
                    headers=self._build_headers(),
                    json=payload,
                )
                if response.status_code != 200:
                    return LLMResponse(
                        content=(
                            f"Azure OpenAI API Error {response.status_code}: "
                            f"{response.text}"
                        ),
                        finish_reason="error",
                    )
                return self._parse_responses_response(response.json())
        except Exception as e:
            return LLMResponse(
                content=f"Error calling Azure OpenAI: {repr(e)}",
                finish_reason="error",
            )

    async def _chat_responses_streaming(
        self,
        deployment_name: str,
        messages: list[dict[str, Any]],
        on_token: Any,
        tools: list[dict[str, Any]],
        max_tokens: int,
        reasoning_effort: str | None,
        tool_choice: str | dict[str, Any] | None,
    ) -> LLMResponse:
        url = self._build_responses_url()
        payload = self._prepare_responses_payload(
            deployment_name,
            messages,
            tools,
            max_tokens,
            reasoning_effort,
            tool_choice,
            stream=True,
        )
        try:
            async with httpx.AsyncClient(timeout=60.0, verify=True) as client:
                async with client.stream(
                    "POST",
                    url,
                    headers=self._build_headers(),
                    json=payload,
                ) as response:
                    if response.status_code != 200:
                        text = await response.aread()
                        return LLMResponse(
                            content=(
                                f"Azure OpenAI API Error {response.status_code}: "
                                f"{text.decode('utf-8', 'ignore')}"
                            ),
                            finish_reason="error",
                        )
                    return await self._consume_responses_sse(response, on_token)
        except Exception as e:
            return LLMResponse(
                content=f"Error calling Azure OpenAI: {repr(e)}",
                finish_reason="error",
            )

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
        """
        Send a chat completion request to Azure OpenAI.

        Args:
            messages: List of message dicts with 'role' and 'content'.
            tools: Optional list of tool definitions in OpenAI format.
            model: Model identifier (used as deployment name).
            max_tokens: Maximum tokens in response (mapped to max_completion_tokens).
            temperature: Sampling temperature.
            reasoning_effort: Optional reasoning effort parameter.

        Returns:
            LLMResponse with content and/or tool calls.
        """
        deployment_name = model or self.default_model
        if deployment_name.startswith("endpoint_") and "/" in deployment_name:
            deployment_name = deployment_name.split("/", 1)[1]
        if self._uses_responses_api(deployment_name, tools):
            return await self._chat_responses(
                deployment_name,
                messages,
                tools,
                max_tokens,
                reasoning_effort,
                tool_choice,
            )
        url = self._build_chat_url(deployment_name)
        headers = self._build_headers()
        payload = self._prepare_request_payload(
            deployment_name,
            messages,
            tools,
            max_tokens,
            temperature,
            reasoning_effort,
            tool_choice=tool_choice,
        )

        try:
            async with httpx.AsyncClient(timeout=60.0, verify=True) as client:
                response = await client.post(url, headers=headers, json=payload)
                if response.status_code != 200:
                    return LLMResponse(
                        content=f"Azure OpenAI API Error {response.status_code}: {response.text}",
                        finish_reason="error",
                    )

                response_data = response.json()
                return self._parse_response(response_data)

        except Exception as e:
            return LLMResponse(
                content=f"Error calling Azure OpenAI: {repr(e)}",
                finish_reason="error",
            )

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
        deployment_name = model or self.default_model
        if deployment_name.startswith("endpoint_") and "/" in deployment_name:
            deployment_name = deployment_name.split("/", 1)[1]
        if self._uses_responses_api(deployment_name, tools):
            return await self._chat_responses_streaming(
                deployment_name,
                messages,
                on_token,
                tools,
                max_tokens,
                reasoning_effort,
                tool_choice,
            )
        url = self._build_chat_url(deployment_name)
        headers = self._build_headers()
        payload = self._prepare_request_payload(
            deployment_name, messages, tools, max_tokens, temperature, reasoning_effort, tool_choice=tool_choice
        )
        payload["stream"] = True

        try:
            async with httpx.AsyncClient(timeout=60.0, verify=True) as client:
                async with client.stream("POST", url, headers=headers, json=payload) as response:
                    if response.status_code != 200:
                        text = await response.aread()
                        return LLMResponse(content=f"Azure OpenAI API Error {response.status_code}: {text.decode('utf-8', 'ignore')}", finish_reason="error")
                    
                    content_text = ""
                    reasoning_content = ""
                    finish_reason = "stop"
                    tool_call_chunks: dict[int, dict[str, Any]] = {}

                    async for line in response.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        data = line[6:].strip()
                        if data == "[DONE]":
                            break
                        if not data:
                            continue
                        try:
                            chunk = json.loads(data)
                        except Exception:
                            continue
                        
                        if not chunk.get("choices"):
                            continue
                        choice = chunk["choices"][0]
                        delta = choice.get("delta", {})
                        if choice.get("finish_reason"):
                            finish_reason = choice["finish_reason"]

                        if delta.get("content"):
                            content_text += delta["content"]
                            if on_token:
                                await on_token(delta["content"])

                        if delta.get("reasoning_content"):
                            reasoning_content += delta["reasoning_content"]
                                
                        if delta.get("tool_calls"):
                            for tc_delta in delta["tool_calls"]:
                                idx = tc_delta.get("index")
                                if idx not in tool_call_chunks:
                                    tool_call_chunks[idx] = {"id": "", "name": "", "arguments": ""}
                                tc = tool_call_chunks[idx]
                                if tc_delta.get("id"):
                                    tc["id"] = tc_delta["id"]
                                fn = tc_delta.get("function", {})
                                if fn.get("name"):
                                    tc["name"] += fn["name"]
                                if fn.get("arguments"):
                                    tc["arguments"] += fn["arguments"]

                    tool_calls = []
                    for idx in sorted(tool_call_chunks.keys()):
                        tc = tool_call_chunks[idx]
                        args = tc["arguments"]
                        if args:
                            try:
                                args = json_repair.loads(args)
                            except Exception:
                                args = {"raw": args}
                        else:
                            args = {}
                        tool_calls.append(ToolCallRequest(id=tc["id"], name=tc["name"], arguments=args))
                        
                    return LLMResponse(
                        content=content_text or None, 
                        tool_calls=tool_calls, 
                        finish_reason=finish_reason,
                        reasoning_content=reasoning_content or None
                    )
        except Exception as e:
            return LLMResponse(content=f"Error calling Azure OpenAI: {repr(e)}", finish_reason="error")

    async def _consume_responses_sse(
        self,
        response: httpx.Response,
        on_token: Any = None,
    ) -> LLMResponse:
        """Consume an Azure Responses stream without changing the Codex provider."""
        content = ""
        tool_calls: list[ToolCallRequest] = []
        tool_call_buffers: dict[str, dict[str, Any]] = {}
        error_messages: set[str] = set()
        finish_reason = "stop"
        usage: dict[str, int] = {}

        async for event in _iter_sse(response):
            event_type = event.get("type")
            if event_type == "response.output_item.added":
                item = event.get("item") or {}
                if item.get("type") == "function_call":
                    key = str(item.get("id") or item.get("call_id") or "")
                    if key:
                        tool_call_buffers[key] = {
                            "id": str(item.get("id") or ""),
                            "call_id": str(item.get("call_id") or ""),
                            "name": str(item.get("name") or ""),
                            "arguments": str(item.get("arguments") or ""),
                        }
            elif event_type == "response.output_text.delta":
                delta = event.get("delta") or ""
                content += delta
                if on_token and delta:
                    await on_token(delta)
            elif event_type in {
                "response.function_call_arguments.delta",
                "response.function_call_arguments.done",
            }:
                key = str(event.get("item_id") or event.get("call_id") or "")
                if key and key in tool_call_buffers:
                    field = "arguments" if event_type.endswith(".done") else "delta"
                    value = event.get(field) or ""
                    if event_type.endswith(".done"):
                        tool_call_buffers[key]["arguments"] = value
                    else:
                        tool_call_buffers[key]["arguments"] += value
            elif event_type == "response.output_item.done":
                item = event.get("item") or {}
                if item.get("type") != "function_call":
                    continue
                key = str(item.get("id") or item.get("call_id") or "")
                buffered = tool_call_buffers.get(key) or {}
                call_id = str(item.get("call_id") or buffered.get("call_id") or "")
                item_id = str(item.get("id") or buffered.get("id") or "")
                raw_arguments = buffered.get("arguments") or item.get("arguments") or "{}"
                try:
                    arguments = json_repair.loads(raw_arguments)
                except Exception:
                    arguments = {"raw": raw_arguments}
                tool_calls.append(
                    ToolCallRequest(
                        id=call_id or item_id,
                        name=str(item.get("name") or buffered.get("name") or ""),
                        arguments=(
                            arguments if isinstance(arguments, dict) else {"raw": arguments}
                        ),
                    )
                )
            elif event_type in {
                "response.completed",
                "response.incomplete",
                "response.failed",
            }:
                final_response = event.get("response") or {}
                status = final_response.get("status") or event_type.removeprefix("response.")
                finish_reason = _map_finish_reason(status)
                usage = self._parse_responses_usage(final_response)
                if event_type == "response.failed":
                    error = final_response.get("error") or {}
                    message = error.get("message") if isinstance(error, dict) else None
                    message = str(message) if message else ""
                    if message and message not in error_messages:
                        content = f"{content}\n\n{message}" if content else message
                        error_messages.add(message)
            elif event_type == "error":
                error = event.get("error") or event
                message = error.get("message") if isinstance(error, dict) else None
                message = str(message or "Azure OpenAI response failed")
                if message not in error_messages:
                    content = f"{content}\n\n{message}" if content else message
                    error_messages.add(message)
                finish_reason = "error"

        return LLMResponse(
            content=content or None,
            tool_calls=tool_calls,
            finish_reason=finish_reason,
            usage=usage,
        )

    def _parse_response(self, response: dict[str, Any]) -> LLMResponse:
        """Parse Azure OpenAI response into our standard format."""
        try:
            choice = response["choices"][0]
            message = choice["message"]

            tool_calls = []
            if message.get("tool_calls"):
                for tc in message["tool_calls"]:
                    # Parse arguments from JSON string if needed
                    args = tc["function"]["arguments"]
                    if isinstance(args, str):
                        args = json_repair.loads(args)

                    tool_calls.append(
                        ToolCallRequest(
                            id=tc["id"],
                            name=tc["function"]["name"],
                            arguments=args,
                        )
                    )

            usage = {}
            if response.get("usage"):
                usage_data = response["usage"]
                usage = {
                    "prompt_tokens": usage_data.get("prompt_tokens", 0),
                    "completion_tokens": usage_data.get("completion_tokens", 0),
                    "total_tokens": usage_data.get("total_tokens", 0),
                }

            reasoning_content = message.get("reasoning_content") or None

            return LLMResponse(
                content=message.get("content"),
                tool_calls=tool_calls,
                finish_reason=choice.get("finish_reason", "stop"),
                usage=usage,
                reasoning_content=reasoning_content,
            )

        except (KeyError, IndexError) as e:
            return LLMResponse(
                content=f"Error parsing Azure OpenAI response: {str(e)}",
                finish_reason="error",
            )

    def _parse_responses_response(self, response: dict[str, Any]) -> LLMResponse:
        """Parse an Azure OpenAI Responses API result."""
        content_parts: list[str] = []
        tool_calls: list[ToolCallRequest] = []

        for item in response.get("output", []) or []:
            if item.get("type") == "message":
                for block in item.get("content", []) or []:
                    if block.get("type") == "output_text" and block.get("text"):
                        content_parts.append(block["text"])
                    elif block.get("type") == "refusal" and block.get("refusal"):
                        content_parts.append(block["refusal"])
            elif item.get("type") == "function_call":
                call_id = str(item.get("call_id") or item.get("id") or "")
                args = item.get("arguments") or "{}"
                if isinstance(args, str):
                    try:
                        args = json_repair.loads(args)
                    except Exception:
                        args = {"raw": args}
                tool_calls.append(
                    ToolCallRequest(
                        id=call_id,
                        name=str(item.get("name") or ""),
                        arguments=args if isinstance(args, dict) else {"raw": args},
                    )
                )

        status = response.get("status")
        if not content_parts and status != "completed":
            error = response.get("error") or {}
            incomplete_details = response.get("incomplete_details") or {}
            message = error.get("message") if isinstance(error, dict) else None
            reason = (
                incomplete_details.get("reason")
                if isinstance(incomplete_details, dict)
                else None
            )
            if message or reason:
                content_parts.append(str(message or reason))
        return LLMResponse(
            content="".join(content_parts) or None,
            tool_calls=tool_calls,
            finish_reason=_map_finish_reason(status),
            usage=self._parse_responses_usage(response),
        )

    @staticmethod
    def _parse_responses_usage(response: dict[str, Any]) -> dict[str, int]:
        usage = response.get("usage") or {}
        return {
            "prompt_tokens": usage.get("input_tokens", 0),
            "completion_tokens": usage.get("output_tokens", 0),
            "total_tokens": usage.get("total_tokens", 0),
        }

    def get_default_model(self) -> str:
        """Get the default model (also used as default deployment name)."""
        return self.default_model
