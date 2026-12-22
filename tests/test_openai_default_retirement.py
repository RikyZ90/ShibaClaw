import asyncio
import inspect
from types import SimpleNamespace

import httpx

from shibaclaw.cli.model_info import find_model_info, get_model_context_limit
from shibaclaw.cli.onboard import _ONBOARD_PROVIDERS
from shibaclaw.thinkers.openai_provider import OpenAIThinker
from shibaclaw.thinkers.registry import find_by_model


class _FakeCompletions:
    def __init__(self):
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="ok", tool_calls=None),
                    finish_reason="stop",
                )
            ],
            usage=None,
        )


class _FakeOpenAI:
    def __init__(self, **_kwargs):
        self.base_url = httpx.URL("https://api.openai.com/v1")
        self.chat = SimpleNamespace(completions=_FakeCompletions())


def test_openai_onboarding_default_has_registered_context_limit():
    default_model = next(
        default_model for name, _, _, default_model, _, _ in _ONBOARD_PROVIDERS if name == "openai"
    )

    assert default_model == "gpt-6-luna"
    assert find_by_model(f"openai/{default_model}").name == "openai"
    assert find_model_info(f"openai/{default_model}") == {
        "max_input_tokens": 922000,
        "max_tokens": 128000,
    }
    assert get_model_context_limit(f"openai/{default_model}") == 922000


def test_openai_thinker_default_sends_luna_compatible_chat_requests(monkeypatch):
    monkeypatch.setattr("shibaclaw.thinkers.openai_provider.AsyncOpenAI", _FakeOpenAI)

    default_model = inspect.signature(OpenAIThinker).parameters["default_model"].default
    thinker = OpenAIThinker(api_key="test-key")
    assert default_model == "openai/gpt-6-luna"
    assert thinker.get_default_model() == default_model

    asyncio.run(thinker.chat([{"role": "user", "content": "hello"}]))
    plain_request = thinker._client.chat.completions.calls[-1]
    assert plain_request["model"] == "gpt-6-luna"
    assert plain_request["max_completion_tokens"] == 4096
    assert "max_tokens" not in plain_request
    assert "temperature" not in plain_request

    tools = [{"type": "function", "function": {"name": "lookup"}}]
    asyncio.run(thinker.chat([{"role": "user", "content": "hello"}], tools=tools))
    tool_request = thinker._client.chat.completions.calls[-1]
    assert tool_request["model"] == "gpt-6-luna"
    assert tool_request["max_completion_tokens"] == 4096
    assert "max_tokens" not in tool_request
    assert "temperature" not in tool_request
    assert tool_request["reasoning_effort"] == "none"
    assert tool_request["tools"] == tools
