import asyncio
from types import SimpleNamespace

import httpx
import pytest
from openai import AsyncOpenAI

from shibaclaw.thinkers.openai_provider import OpenAIThinker, _merge_reasoning_details


class _FakeCompletions:
    def __init__(self):
        self.calls = []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if kwargs.get("stream"):
            return _FakeStream()
        return SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content="ok", tool_calls=None),
                    finish_reason="stop",
                )
            ],
            usage=None,
        )


class _FakeStream:
    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


def _capture_chat_kwargs(
    model,
    *,
    streaming,
    provider_name="openai",
    base_url="https://example.com/v1",
    gateway=None,
    reasoning_effort=None,
    tools=None,
):
    completions = _FakeCompletions()
    thinker = object.__new__(OpenAIThinker)
    thinker._provider_name = provider_name
    thinker.default_model = model
    thinker._gateway = gateway
    thinker._client = SimpleNamespace(
        base_url=httpx.URL(base_url),
        chat=SimpleNamespace(completions=completions),
    )

    method = thinker.chat_streaming if streaming else thinker.chat
    asyncio.run(
        method(
            [{"role": "user", "content": "hi"}],
            reasoning_effort=reasoning_effort,
            tools=tools,
        )
    )
    return completions.calls[0]


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    ("model", "provider_name", "base_url", "gateway", "uses_reasoning_params"),
    [
        ("gpt-6.2-sol", "openai", "https://example.com/v1", None, False),
        ("gpt-6-luna", "custom", "https://api.openai.com/v1", None, True),
        ("o1", "openai", "https://api.openai.com/v1", None, True),
        ("o3", "custom", "https://eu.api.openai.com/v1", None, True),
        ("gpt-5-mini", "openai", "https://api.openai.com/v1", None, True),
        ("gpt-4o", "openai", "https://api.openai.com/v1", None, False),
        ("gpt-5-chat-latest", "openai", "https://api.openai.com/v1", None, False),
        ("gpt-6.2-sol", "openai", "http://localhost:8000/v1", None, False),
        (
            "openai/gpt-6.2-sol",
            "openrouter",
            "https://openrouter.ai/api/v1",
            SimpleNamespace(is_gateway=True, strip_model_prefix=False),
            False,
        ),
        (
            "gpt-6.2-sol",
            "openai",
            "https://api.openai.com/v1",
            SimpleNamespace(is_gateway=True, strip_model_prefix=False),
            False,
        ),
    ],
)
def test_chat_uses_direct_openai_reasoning_parameters(
    streaming,
    model,
    provider_name,
    base_url,
    gateway,
    uses_reasoning_params,
):
    kwargs = _capture_chat_kwargs(
        model,
        streaming=streaming,
        provider_name=provider_name,
        base_url=base_url,
        gateway=gateway,
    )

    if uses_reasoning_params:
        assert kwargs["max_completion_tokens"] == 4096
        assert "max_tokens" not in kwargs
        assert "temperature" not in kwargs
    else:
        assert kwargs["max_tokens"] == 4096
        assert kwargs["temperature"] == 0.7
        assert "max_completion_tokens" not in kwargs


def test_openai_provider_uses_sdk_default_base_url(monkeypatch):
    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    thinker = OpenAIThinker(
        api_key="test-key",
        provider_name="openai",
        api_base=None,
        default_model="gpt-6.2-sol",
    )
    try:
        assert thinker._client.base_url.host == "api.openai.com"
    finally:
        asyncio.run(thinker._client.close())


def test_openai_provider_honors_sdk_base_url_environment(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://openai-proxy.example/v1")
    thinker = OpenAIThinker(
        api_key="test-key",
        provider_name="openai",
        api_base=None,
        default_model="gpt-6.2-sol",
    )
    try:
        assert thinker._client.base_url.host == "openai-proxy.example"
    finally:
        asyncio.run(thinker._client.close())


def test_openai_provider_debug_log_excludes_base_url_credentials(monkeypatch):
    messages = []
    monkeypatch.setattr("shibaclaw.thinkers.openai_provider.logger.debug", messages.append)
    monkeypatch.setenv(
        "OPENAI_BASE_URL",
        "https://synthetic-user:synthetic-password@openai-proxy.example/v1"
        "?token=synthetic-token",
    )

    thinker = OpenAIThinker(
        api_key="test-key",
        provider_name="openai",
        api_base=None,
        default_model="gpt-6.2-sol",
    )
    try:
        message = messages[-1]
        assert "openai-proxy.example" in message
        assert "synthetic-user" not in message
        assert "synthetic-password" not in message
        assert "synthetic-token" not in message
    finally:
        asyncio.run(thinker._client.close())


def test_openai_provider_explicit_base_url_uses_reasoning_parameters(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://ignored.example/v1")
    thinker = OpenAIThinker(
        api_key="test-key",
        provider_name="openai",
        api_base="https://api.openai.com/v1",
        default_model="gpt-6.2-sol",
    )
    try:
        assert thinker._client.base_url.host == "api.openai.com"
        assert thinker._uses_openai_reasoning_params("gpt-6.2-sol") is True
    finally:
        asyncio.run(thinker._client.close())


def test_openai_compatible_provider_uses_nonempty_registry_default(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://ignored.example/v1")
    thinker = OpenAIThinker(
        api_key="test-key",
        provider_name="deepseek",
        api_base=None,
        default_model="deepseek/deepseek-chat",
    )
    try:
        assert thinker._client.base_url.host == "api.deepseek.com"
    finally:
        asyncio.run(thinker._client.close())


def test_edenai_gateway_uses_registry_default_and_keeps_model_prefix(monkeypatch):
    from shibaclaw.config.schema import ProvidersConfig
    from shibaclaw.thinkers.registry import find_by_name, find_gateway

    spec = find_by_name("edenai")
    assert spec is not None
    assert spec.env_key == "EDENAI_API_KEY"
    assert spec.is_gateway
    assert find_gateway(api_base="https://api.edenai.run/v3") is spec
    assert "edenai" in ProvidersConfig.model_fields

    monkeypatch.delenv("OPENAI_BASE_URL", raising=False)
    thinker = OpenAIThinker(
        api_key="test-key",
        provider_name="edenai",
        api_base=None,
        default_model="openai/gpt-latest",
    )
    completions = _FakeCompletions()
    real_client = thinker._client
    try:
        assert real_client.base_url.host == "api.edenai.run"
        assert real_client.base_url.path.rstrip("/") == "/v3"
        thinker._client = SimpleNamespace(
            base_url=real_client.base_url,
            chat=SimpleNamespace(completions=completions),
        )
        asyncio.run(thinker.chat([{"role": "user", "content": "hi"}]))
        assert completions.calls[0]["model"] == "openai/gpt-latest"
    finally:
        asyncio.run(real_client.close())


def test_openai_compatible_provider_with_empty_default_ignores_sdk_fallback(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "https://ignored.example/v1")
    thinker = OpenAIThinker(
        api_key="test-key",
        provider_name="vllm",
        api_base=None,
        default_model="vllm/test-model",
    )
    try:
        assert thinker._client.base_url.host not in {
            "ignored.example",
            "api.openai.com",
        }
    finally:
        asyncio.run(thinker._client.close())


@pytest.mark.parametrize("streaming", [False, True])
def test_openai_reasoning_parameters_omit_temperature_for_none_effort(streaming):
    kwargs = _capture_chat_kwargs(
        "gpt-6.2-sol",
        streaming=streaming,
        base_url="https://api.openai.com/v1",
        reasoning_effort="none",
    )

    assert kwargs["reasoning_effort"] == "none"
    assert "temperature" not in kwargs


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize("reasoning_effort", [None, "high"])
def test_luna_tool_request_normalizes_saved_effort_to_none(streaming, reasoning_effort):
    kwargs = _capture_chat_kwargs(
        "gpt-6-luna",
        streaming=streaming,
        base_url="https://api.openai.com/v1",
        reasoning_effort=reasoning_effort,
        tools=[{"type": "function", "function": {"name": "lookup"}}],
    )

    assert kwargs["reasoning_effort"] == "none"
    assert kwargs["tool_choice"] == "auto"
    assert kwargs["tools"]


@pytest.mark.parametrize("streaming", [False, True])
@pytest.mark.parametrize(
    ("model", "provider_name", "base_url", "gateway", "reasoning_effort"),
    [
        ("gpt-5.2", "openai", "https://api.openai.com/v1", None, "xhigh"),
        (
            "anthropic/claude-sonnet-4.5",
            "openrouter",
            "https://openrouter.ai/api/v1",
            SimpleNamespace(is_gateway=True, strip_model_prefix=False),
            "high",
        ),
    ],
)
def test_unrecognized_effort_is_preserved_at_request_time(
    streaming, model, provider_name, base_url, gateway, reasoning_effort
):
    kwargs = _capture_chat_kwargs(
        model,
        streaming=streaming,
        provider_name=provider_name,
        base_url=base_url,
        gateway=gateway,
        reasoning_effort=reasoning_effort,
        tools=[{"type": "function", "function": {"name": "lookup"}}],
    )

    assert kwargs["reasoning_effort"] == reasoning_effort


@pytest.mark.parametrize(
    ("model", "provider_name", "base_url", "gateway", "expected"),
    [
        ("openai/gpt-6.2-sol", "openai", "https://api.openai.com/v1", None, True),
        ("GPT-6.2-SOL", "custom", "https://api.openai.com/v1", None, True),
        ("o1", "openai", "https://api.openai.com/v1", None, True),
        ("gpt-5-mini", "openai", "https://api.openai.com/v1", None, True),
        (
            "o4-mini-deep-research",
            "openai",
            "https://us.api.openai.com/v1",
            SimpleNamespace(is_gateway=False),
            True,
        ),
        ("o3", "custom", "https://eu.api.openai.com/v1", None, True),
        ("o3", "openai", "http://localhost:8000/v1", None, False),
        ("o1", "custom", "https://api.openai.com.evil.example/v1", None, False),
        (
            "gpt-6.2-sol",
            "openai",
            "https://api.openai.com/v1",
            SimpleNamespace(is_gateway=True),
            False,
        ),
    ],
)
def test_openai_reasoning_parameter_detection(
    model,
    provider_name,
    base_url,
    gateway,
    expected,
):
    thinker = object.__new__(OpenAIThinker)
    thinker._provider_name = provider_name
    thinker._gateway = gateway
    thinker._client = SimpleNamespace(base_url=httpx.URL(base_url))

    assert thinker._uses_openai_reasoning_params(model) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("base_url", "uses_gemini_catalog"),
    [
        ("https://generativelanguage.googleapis.com/v1beta/openai/", True),
        ("https://generativelanguage.googleapis.com.evil.example/v1/", False),
    ],
)
async def test_model_catalog_requires_exact_gemini_hostname(base_url, uses_gemini_catalog):
    calls = {"openai": 0, "gemini": 0}

    class FakeModels:
        async def list(self):
            calls["openai"] += 1
            return SimpleNamespace(data=[{"id": "openai-compatible"}])

    thinker = object.__new__(OpenAIThinker)
    thinker._client = SimpleNamespace(base_url=httpx.URL(base_url), models=FakeModels())

    async def gemini_catalog():
        calls["gemini"] += 1
        return [{"id": "gemini-catalog"}]

    thinker._gemini_catalog = gemini_catalog

    models = await thinker._catalog_rows()

    assert calls["gemini"] == int(uses_gemini_catalog)
    assert calls["openai"] == int(not uses_gemini_catalog)
    assert models == [{"id": "gemini-catalog" if uses_gemini_catalog else "openai-compatible"}]


@pytest.mark.asyncio
@pytest.mark.parametrize("host", ["localhost", "127.0.0.1"])
async def test_local_model_catalog_preserves_configured_auth_and_headers(host):
    requests = []

    async def handle(request):
        requests.append(request)
        return httpx.Response(200, json={"data": [{"id": "local-model"}], "object": "list"})

    thinker = object.__new__(OpenAIThinker)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http_client:
        async with AsyncOpenAI(
            api_key="local-secret",
            base_url=f"http://{host}:3000/v1",
            default_headers={"X-Proxy-Auth": "configured-header"},
            http_client=http_client,
        ) as client:
            thinker._client = client
            models = await thinker.get_available_models()

    assert models == [{"id": "local-model", "name": "local-model"}]
    assert len(requests) == 1
    assert requests[0].url.path == "/v1/models"
    assert requests[0].headers["authorization"] == "Bearer local-secret"
    assert requests[0].headers["X-Proxy-Auth"] == "configured-header"


def test_parse_response_preserves_provider_specific_tool_call_fields():
    thinker = object.__new__(OpenAIThinker)
    tool_call = SimpleNamespace(
        id="call_1",
        function=SimpleNamespace(
            name="default_api:list_dir",
            arguments='{"path": "/tmp"}',
            model_extra={"vendor_field": "nested-extra"},
        ),
        model_extra={
            "thought_signature": "sig-123",
            "provider_field": "top-extra",
        },
    )
    msg = SimpleNamespace(content=None, tool_calls=[tool_call])
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=msg, finish_reason="tool_calls")],
        usage=None,
    )

    parsed = OpenAIThinker._parse_response(thinker, response)

    assert len(parsed.tool_calls) == 1
    serialized = parsed.tool_calls[0].to_openai_tool_call()
    assert serialized["thought_signature"] == "sig-123"
    assert serialized["provider_field"] == "top-extra"
    assert serialized["function"]["vendor_field"] == "nested-extra"


def test_tool_call_serialization_flattens_extra_fields():
    thinker = object.__new__(OpenAIThinker)
    tool_call = SimpleNamespace(
        id="call_2",
        function=SimpleNamespace(
            name="default_api:list_dir",
            arguments='{"path": "/Users"}',
        ),
        model_extra={"thought_signature": "sig-456"},
    )
    msg = SimpleNamespace(content=None, tool_calls=[tool_call])
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=msg, finish_reason="tool_calls")],
        usage=None,
    )

    serialized = (
        OpenAIThinker._parse_response(thinker, response).tool_calls[0].to_openai_tool_call()
    )

    assert "provider_specific_fields" not in serialized
    assert "function" in serialized
    assert serialized["thought_signature"] == "sig-456"


def test_chat_streaming_preserves_provider_specific_tool_call_fields():
    class FakeStream:
        def __init__(self, chunks):
            self._chunks = chunks

        def __aiter__(self):
            self._iter = iter(self._chunks)
            return self

        async def __anext__(self):
            try:
                return next(self._iter)
            except StopIteration:
                raise StopAsyncIteration

    class FakeCompletions:
        def __init__(self, chunks):
            self._chunks = chunks

        async def create(self, **kwargs):
            return FakeStream(self._chunks)

    thinker = object.__new__(OpenAIThinker)
    thinker._provider_name = "google_genai"
    thinker.default_model = "gemini-3.1-flash-lite-preview"
    thinker._provider_name = "dummy"
    thinker._gateway = None
    thinker._client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=FakeCompletions(
                [
                    SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                finish_reason=None,
                                delta=SimpleNamespace(
                                    content=None,
                                    reasoning_content=None,
                                    tool_calls=[
                                        SimpleNamespace(
                                            index=0,
                                            id="call_stream_1",
                                            function=SimpleNamespace(
                                                name="default_api:list_dir",
                                                arguments='{"path": "/tmp"}',
                                                model_extra={"vendor_field": "nested-extra"},
                                            ),
                                            model_extra={"thought_signature": "sig-stream"},
                                        ),
                                    ],
                                ),
                            ),
                        ],
                    ),
                    SimpleNamespace(
                        choices=[
                            SimpleNamespace(
                                finish_reason="tool_calls",
                                delta=SimpleNamespace(
                                    content=None,
                                    reasoning_content=None,
                                    tool_calls=None,
                                ),
                            ),
                        ],
                    ),
                ]
            ),
        ),
    )

    response = asyncio.run(
        OpenAIThinker.chat_streaming(
            thinker,
            messages=[{"role": "user", "content": "hi"}],
        ),
    )

    assert len(response.tool_calls) == 1
    serialized = response.tool_calls[0].to_openai_tool_call()
    assert serialized["thought_signature"] == "sig-stream"
    assert serialized["function"]["vendor_field"] == "nested-extra"


def test_merge_reasoning_details_replaces_repeated_streamed_blocks():
    accumulated = [{"type": "reasoning.encrypted", "data": "partial"}]

    _merge_reasoning_details(
        accumulated,
        [{"type": "reasoning.encrypted", "data": "complete"}],
    )

    assert accumulated == [{"type": "reasoning.encrypted", "data": "complete"}]


def test_github_copilot_get_available_models_refreshes_session_token():
    from shibaclaw.thinkers.github_copilot_provider import GithubCopilotThinker

    class FakeModels:
        async def list(self):
            return SimpleNamespace(
                data=[SimpleNamespace(id="gpt-4.1", name="GPT-4.1")],
            )

    thinker = object.__new__(GithubCopilotThinker)
    thinker._client = SimpleNamespace(api_key="dummy", models=FakeModels())

    async def fake_get_session_token():
        return "copilot-session-token"

    thinker._get_session_token = fake_get_session_token

    models = asyncio.run(GithubCopilotThinker.get_available_models(thinker))

    assert thinker._client.api_key == "copilot-session-token"
    assert models == [{"id": "gpt-4.1", "name": "GPT-4.1"}]
