import asyncio
import builtins
from types import SimpleNamespace

import pytest

import shibaclaw.agent.tools.web as web_mod
from shibaclaw.agent.tools.web import WebSearchTool


def _tool(provider="webrouter"):
    cfg = SimpleNamespace(provider=provider, max_results=5, base_url="", resolve_api_key=lambda: "stored-key")
    return WebSearchTool(cfg)  # type: ignore[arg-type]


class _FakeRouter:
    instances: list["_FakeRouter"] = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls = []
        _FakeRouter.instances.append(self)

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
    web_router = pytest.importorskip("web_router")
    _FakeRouter.instances = []
    monkeypatch.setattr(web_router, "AsyncWebRouter", _FakeRouter)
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


def test_webrouter_router_is_built_once(fake_router):
    tool = _tool()
    asyncio.run(tool.execute("one"))
    asyncio.run(tool.execute("two"))
    assert len(fake_router.instances) == 1
    assert [q for q, _ in fake_router.instances[0].calls] == ["one", "two"]


def test_webrouter_failure_is_reported_not_raised(fake_router, monkeypatch):
    async def boom(self, query, **kwargs):
        raise RuntimeError("all providers failed")

    monkeypatch.setattr(fake_router, "search", boom)
    out = asyncio.run(_tool().execute("shiba"))
    assert out == "Error: WebRouter search failed (all providers failed)"


def test_webrouter_not_installed_names_the_extra(monkeypatch):
    real_import = builtins.__import__

    def no_webrouter(name, *args, **kwargs):
        if name == "web_router":
            raise ImportError(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_webrouter)
    out = asyncio.run(_tool().execute("shiba"))
    assert out == "Error: WebRouter is not installed. Install it with: pip install 'shibaclaw[webrouter]'"
