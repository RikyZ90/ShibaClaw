import asyncio
import builtins
import sys
from types import ModuleType, SimpleNamespace

import pytest

import shibaclaw.agent.tools.web as web_mod
from shibaclaw.agent.tools.web import WebSearchTool


def _tool(provider="webrouter", proxy=None):
    cfg = SimpleNamespace(provider=provider, max_results=5, base_url="", resolve_api_key=lambda: "stored-key")
    return WebSearchTool(cfg, proxy=proxy)  # type: ignore[arg-type]


class _FakeRouter:
    instances: list["_FakeRouter"] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls = []
        self.closed = False
        _FakeRouter.instances.append(self)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True

    async def search(self, query, **kwargs):
        self.calls.append((query, kwargs))
        return SimpleNamespace(
            results=[
                SimpleNamespace(url="https://example.org/a", title="A", description="desc a", content="body a"),
                SimpleNamespace(url="https://example.org/b", title="B", description="", content="x" * 900),
            ]
        )


@pytest.fixture
def fake_router(monkeypatch):
    """A stand-in ``web_router`` module, so these tests run without the optional extra installed."""
    module = ModuleType("web_router")
    module.AsyncWebRouter = _FakeRouter  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "web_router", module)
    _FakeRouter.instances = []
    return _FakeRouter


def test_webrouter_is_keyless_and_formats_results(fake_router, monkeypatch):
    monkeypatch.setenv("TAVILY_API_KEY", "tavily-key")  # must never be read by WebRouter
    out = asyncio.run(_tool().execute("shiba", count=3))

    router = fake_router.instances[0]
    assert router.kwargs == {"use_environment": False}
    query, kwargs = router.calls[0]
    assert query == "shiba"
    assert kwargs["max_results"] == 3
    assert kwargs["data_apis"] is False
    assert kwargs["timeout"] == web_mod.WEBROUTER_TIMEOUT_S
    assert "1. A\n   https://example.org/a\n   desc a" in out
    assert "2. B\n   https://example.org/b\n   " + "x" * 500 in out
    assert "x" * 501 not in out


def test_webrouter_router_is_closed_after_each_search(fake_router):
    tool = _tool()
    asyncio.run(tool.execute("one"))
    asyncio.run(tool.execute("two"))
    assert len(fake_router.instances) == 2
    assert all(router.closed for router in fake_router.instances)


def test_webrouter_router_is_closed_when_search_fails(fake_router, monkeypatch):
    async def boom(self, query, **kwargs):
        raise RuntimeError("all providers failed")

    monkeypatch.setattr(fake_router, "search", boom)
    out = asyncio.run(_tool().execute("shiba"))
    assert out == "Error: WebRouter search failed (all providers failed)"
    assert fake_router.instances[0].closed


def test_webrouter_refuses_a_configured_proxy(fake_router):
    out = asyncio.run(_tool(proxy="http://proxy.internal:8080").execute("shiba"))
    assert out.startswith("Error: the webrouter search provider cannot use tools.web.proxy")
    assert fake_router.instances == []  # no request is made around the proxy


def test_webrouter_not_installed_names_the_extra(monkeypatch):
    real_import = builtins.__import__

    def no_webrouter(name, *args, **kwargs):
        if name == "web_router":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_webrouter)
    out = asyncio.run(_tool().execute("shiba"))
    assert out == "Error: WebRouter is not installed. Install it with: pip install 'shibaclaw[webrouter]'"


@pytest.mark.skipif(sys.version_info < (3, 11), reason="webrouter needs Python 3.11+")
def test_real_router_supports_async_with():
    web_router = pytest.importorskip("web_router")
    assert hasattr(web_router.AsyncWebRouter, "__aenter__")
    assert hasattr(web_router.AsyncWebRouter, "__aexit__")


@pytest.mark.asyncio
async def test_settings_page_saves_webrouter_as_search_provider(monkeypatch, tmp_path):
    """The WebUI's Search Provider field posts tools.web.search.provider; "webrouter" must save and reload."""
    import json
    from unittest.mock import AsyncMock

    from starlette.requests import Request

    from shibaclaw.config import loader
    from shibaclaw.config.schema import Config
    from shibaclaw.webui.agent_manager import agent_manager
    from shibaclaw.webui.routers import settings

    class Vault:
        def is_setup(self):
            return True

        def get_secret(self, namespace, key):
            return None

        def set_secret(self, namespace, key, value):
            pass

        def delete_secret(self, namespace, key):
            pass

    monkeypatch.setattr("shibaclaw.security.credential_manager.get_credential_manager", lambda: Vault())
    monkeypatch.setattr("shibaclaw.config.history.append_config_history", lambda **kwargs: None)
    monkeypatch.setattr(agent_manager, "config", Config())
    monkeypatch.setattr(agent_manager, "reload_config", AsyncMock())
    path = tmp_path / "config.json"
    monkeypatch.setattr(loader, "get_config_path", lambda: path)
    monkeypatch.setattr(loader, "_get_cm_if_active", lambda: None)

    payload = {"tools": {"web": {"search": {"provider": "webrouter", "maxResults": 5}}}}

    async def receive():
        return {"type": "http.request", "body": json.dumps(payload).encode(), "more_body": False}

    request = Request({"type": "http", "method": "POST", "path": "/api/settings", "headers": [], "query_string": b""}, receive)
    response = await settings.api_settings_post(request)

    assert response.status_code == 200
    assert agent_manager.config.tools.web.search.provider == "webrouter"
    assert loader.load_config(path).tools.web.search.provider == "webrouter"
    tool = WebSearchTool(config=agent_manager.config.tools.web.search)
    assert tool.config.provider == "webrouter"
