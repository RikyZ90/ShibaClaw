import json
from types import SimpleNamespace

import pytest
from starlette.requests import Request

from shibaclaw.config.loader import _migrate_config
from shibaclaw.config.schema import Config
from shibaclaw.webui.agent_manager import agent_manager
from shibaclaw.webui.routers.settings import (
    _normalize_model_entry,
    api_models_get,
    api_settings_post,
)


def _json_request(payload: dict) -> Request:
    body = json.dumps(payload).encode("utf-8")

    async def receive() -> dict:
        return {"type": "http.request", "body": body, "more_body": False}

    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/settings",
            "headers": [(b"content-type", b"application/json")],
            "client": ("127.0.0.1", 12345),
        },
        receive,
    )


def _get_request(path: str = "/api/models", query_string: str = "") -> Request:
    async def receive() -> dict:
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "query_string": query_string.encode("utf-8"),
            "headers": [],
            "client": ("127.0.0.1", 12345),
        },
        receive,
    )


def test_model_catalog_gates_luna_efforts_by_provider_tool_api():
    advertised = {
        "id": "gpt-6-luna",
        "reasoning_efforts": ["low", "medium", "high"],
    }

    assert _normalize_model_entry("openai", advertised, "openai")["reasoning_efforts"] == [
        "none"
    ]
    assert _normalize_model_entry("openrouter", advertised, "openrouter")[
        "reasoning_efforts"
    ] == ["low", "medium", "high"]
    assert _normalize_model_entry(
        "azure_openai",
        {"id": "gpt-6.2-sol"},
        "azure_openai",
    )["reasoning_efforts"] == ["low", "medium", "high"]


@pytest.mark.asyncio
async def test_api_settings_get_redacts_camelcase_and_nested_credentials(monkeypatch):
    from shibaclaw.webui.routers import settings

    async def no_vault_placeholders(data):
        return data

    config = Config.model_validate(
        {
            "channels": {
                "telegram": {"botToken": "telegram-secret-1234"},
                "email": {"imapPassword": "email-secret-1234"},
            },
            "tools": {
                "mcpServers": {
                    "demo": {
                        "env": {"OPENAI_API_KEY": "environment-secret-1234"},
                        "headers": {"Authorization": "Bearer header-secret-1234"},
                    }
                }
            },
        }
    )
    monkeypatch.setattr(agent_manager, "config", config)
    monkeypatch.setattr(settings, "_inject_vault_placeholders", no_vault_placeholders)

    response = await settings.api_settings_get(_get_request("/api/settings"))
    payload = json.loads(response.body)

    assert response.status_code == 200
    assert payload["channels"]["telegram"]["botToken"] != "telegram-secret-1234"
    assert payload["channels"]["email"]["imapPassword"] != "email-secret-1234"
    assert payload["tools"]["mcpServers"]["demo"]["env"]["OPENAI_API_KEY"] != "environment-secret-1234"
    assert payload["tools"]["mcpServers"]["demo"]["headers"]["Authorization"] != "Bearer header-secret-1234"


@pytest.mark.asyncio
async def test_api_settings_post_replaces_deleted_mcp_servers(monkeypatch):
    import shibaclaw.cli.commands as commands_module

    original_config = agent_manager.config
    original_provider = agent_manager.provider
    saved_configs = []

    async def fake_reset_agent():
        return None

    def fake_save_config(config, config_path=None):
        saved_configs.append(config)

    def fake_get_config_path():
        import pathlib
        import tempfile
        return pathlib.Path(tempfile.gettempdir()) / "test_config.json"



    from unittest.mock import MagicMock
    mock_cm = MagicMock()
    mock_cm.get_secret.side_effect = lambda ns, key: "sk-or-test" if ns == "providers" and "openrouter" in key else None
    monkeypatch.setattr("shibaclaw.security.credential_manager.get_credential_manager", lambda: mock_cm)

    monkeypatch.setattr(
        agent_manager,
        "config",
        Config.model_validate(
            {
                "tools": {
                    "mcpServers": {
                        "keep": {"command": "python", "args": ["-m", "keep"]},
                        "delete": {"command": "python", "args": ["-m", "delete"]},
                    }
                }
            }
        ),
    )
    monkeypatch.setattr(agent_manager, "provider", None)
    monkeypatch.setattr(agent_manager, "reset_agent", fake_reset_agent)
    monkeypatch.setattr("shibaclaw.webui.routers.settings.get_config_path", fake_get_config_path, raising=False)
    # The actual import inside settings is from shibaclaw.config.loader
    monkeypatch.setattr("shibaclaw.config.loader.get_config_path", fake_get_config_path)
    monkeypatch.setattr(commands_module, "_make_provider", lambda cfg, exit_on_error=False: SimpleNamespace())

    try:
        response = await api_settings_post(
            _json_request({"tools": {"mcpServers": {"keep": {"command": "python", "args": ["-m", "keep"]}}}})
        )

        assert response.status_code == 200
        assert set(agent_manager.config.tools.mcp_servers) == {"keep"}
    finally:
        agent_manager.config = original_config
        agent_manager.provider = original_provider


@pytest.mark.asyncio
async def test_api_models_get_handles_cancelled_error(monkeypatch):
    import asyncio
    import shibaclaw.cli.auth as auth_module
    import shibaclaw.cli.base as base_module
    from unittest.mock import MagicMock
    mock_cm = MagicMock()
    mock_cm.get_secret.return_value = "sk-test"
    monkeypatch.setattr("shibaclaw.security.credential_manager.get_credential_manager", lambda: mock_cm)

    original_config = agent_manager.config
    original_provider = agent_manager.provider

    class FailingProvider:
        async def get_available_models(self):
            raise asyncio.CancelledError()

    def fake_make_provider(cfg, exit_on_error=False):
        return FailingProvider()

    monkeypatch.setattr(
        agent_manager,
        "config",
        Config.model_validate(
            {
                "providers": {
                    "openrouter": {},
                },
            }
        ),
    )
    monkeypatch.setattr(agent_manager, "provider", None)
    monkeypatch.setattr(base_module, "_make_provider", fake_make_provider)
    monkeypatch.setattr(auth_module, "_is_oauth_authenticated", lambda spec: True)

    try:
        response = await api_models_get(_get_request())
        payload = json.loads(response.body)

        assert response.status_code == 200
        assert len(payload["errors"]) > 0
        assert any(e["provider"] == "openrouter" for e in payload["errors"])
        assert payload["models"] == []
    finally:
        agent_manager.config = original_config
        agent_manager.provider = original_provider


def test_migrate_config_keeps_empty_mcp_servers_empty():
    migrated = _migrate_config({"channels": {}, "tools": {"mcpServers": {}}})

    assert migrated["tools"]["mcpServers"] == {}


def test_migrate_config_exposes_telegram_secretary_controls():
    migrated = _migrate_config({"channels": {"telegram": {"token": "test"}}})

    assert migrated["channels"]["telegram"] == {
        "token": "test",
        "openGroups": False,
        "businessAutoReply": False,
        "historyMaxAgeHours": 24.0,
        "triggerWords": [],
    }


@pytest.mark.asyncio
async def test_api_models_get_aggregates_all_configured_providers(monkeypatch):
    from unittest.mock import MagicMock
    mock_cm = MagicMock()
    mock_cm.get_secret.side_effect = lambda ns, key: "sk-or-test" if ns == "providers" and "openrouter" in key else None
    monkeypatch.setattr("shibaclaw.security.credential_manager.get_credential_manager", lambda: mock_cm)

    import shibaclaw.cli.auth as auth_module
    import shibaclaw.cli.base as base_module

    original_config = agent_manager.config
    original_provider = agent_manager.provider

    class FakeProvider:
        def __init__(self, provider_name: str):
            self.provider_name = provider_name

        async def get_available_models(self):
            if self.provider_name == "openrouter":
                return [{"id": "google/gemma-4-31b-it", "name": "Gemma 4 31B"}]
            if self.provider_name == "github_copilot":
                return [{"id": "gpt-4.1", "name": "GPT-4.1"}]
            return []

    def fake_make_provider(cfg, exit_on_error=False):
        return FakeProvider(cfg.agents.defaults.provider)

    monkeypatch.setattr(
        agent_manager,
        "config",
        Config.model_validate(
            {
                "agents": {"defaults": {"model": "openrouter/google/gemma-4-31b-it"}},
                "providers": {
                    "openrouter": {},
                    "githubCopilot": {},
                },
            }
        ),
    )
    monkeypatch.setattr(agent_manager, "provider", None)
    monkeypatch.setattr(base_module, "_make_provider", fake_make_provider)
    monkeypatch.setattr(
        auth_module,
        "_is_oauth_authenticated",
        lambda spec: spec.name == "github_copilot",
    )

    try:
        response = await api_models_get(_get_request())
        payload = json.loads(response.body)

        assert response.status_code == 200
        assert payload["errors"] == []
        assert payload["models"] == [
            {
                "id": "openrouter/google/gemma-4-31b-it",
                "raw_id": "google/gemma-4-31b-it",
                "name": "Gemma 4 31B",
                "provider": "openrouter",
                "provider_label": "OpenRouter",
                "supports_reasoning": False,
                "reasoning_efforts": [],
            },
            {
                "id": "github_copilot/gpt-4.1",
                "raw_id": "gpt-4.1",
                "name": "GPT-4.1",
                "provider": "github_copilot",
                "provider_label": "Github Copilot",
                "supports_reasoning": False,
                "reasoning_efforts": [],
            },
        ]
    finally:
        agent_manager.config = original_config
        agent_manager.provider = original_provider
