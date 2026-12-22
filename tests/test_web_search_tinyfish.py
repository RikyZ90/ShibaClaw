import asyncio
from types import SimpleNamespace

import httpx
import pytest

from shibaclaw.agent.tools.web import WebSearchTool

PAYLOAD = {
    "query": "shiba",
    "results": [
        {"position": 1, "site_name": "a", "title": "A", "url": "https://example.org/a", "snippet": "snippet a"},
        {"position": 2, "site_name": "b", "title": "B", "url": "https://example.org/b", "snippet": "snippet b"},
        {"position": 3, "site_name": "c", "title": "C", "url": "https://example.org/c", "snippet": "snippet c"},
    ],
}


def _tool(handler, key=""):
    cfg = SimpleNamespace(provider="tinyfish", max_results=5, base_url="", resolve_api_key=lambda: key)
    tool = WebSearchTool(cfg)  # type: ignore[arg-type]
    tool._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return tool


def test_tinyfish_search_request_and_format(monkeypatch):
    monkeypatch.setenv("TINYFISH_API_KEY", "env-key")
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=PAYLOAD)

    out = asyncio.run(_tool(handler, key="stored-brave-key").execute("shiba", count=2))
    req = seen[0]
    assert req.method == "GET" and req.url.host == "api.search.tinyfish.ai"
    assert dict(req.url.params) == {"query": "shiba"}
    assert req.headers["X-API-Key"] == "env-key"
    assert req.headers["X-TF-Client-Name"] == "shibaclaw"
    assert "1. A\n   https://example.org/a\n   snippet a" in out
    assert "2. B" in out and "3. C" not in out


def test_tinyfish_env_key_and_long_query(monkeypatch):
    monkeypatch.setenv("TINYFISH_API_KEY", "env-key")
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={"results": []})

    out = asyncio.run(_tool(handler).execute("x" * 2500))
    assert seen[0].headers["X-API-Key"] == "env-key"
    assert len(seen[0].url.params["query"]) == 2000
    assert out == "No results for: " + "x" * 2000


def test_tinyfish_settings_key_is_never_sent(monkeypatch):
    monkeypatch.delenv("TINYFISH_API_KEY", raising=False)
    tool = _tool(lambda r: pytest.fail("TinySearch must not be called without a key"), key="stored-brave-key")

    async def ddg(query, n):
        return "ddg"

    tool._search_duckduckgo = ddg
    assert asyncio.run(tool.execute("q")) == "ddg"


@pytest.mark.parametrize(
    "status,text",
    [(400, "rejected the request"), (401, "rejected the API key"), (402, "no credits"),
     (403, "refused the request upstream"), (429, "rate limit"), (500, "HTTP 500")],
)
def test_tinyfish_http_errors(monkeypatch, status, text):
    monkeypatch.setenv("TINYFISH_API_KEY", "k")
    out = asyncio.run(_tool(lambda r: httpx.Response(status, json={"error": {"message": "x"}})).execute("q"))
    assert out.startswith("Error:") and text in out and f"HTTP {status}" in out


@pytest.mark.parametrize("key", ["secret\r\nX-Evil: 1", "sécret-key", "secret key"])
def test_tinyfish_bad_key_is_refused_without_echo(monkeypatch, key):
    monkeypatch.setenv("TINYFISH_API_KEY", key)
    out = asyncio.run(_tool(lambda r: pytest.fail("must not send")).execute("q"))
    assert out == "Error: the TinyFish API key contains characters that are not allowed"


def test_tinyfish_network_error_hides_details(monkeypatch):
    monkeypatch.setenv("TINYFISH_API_KEY", "env-key")

    def handler(request):
        raise httpx.ConnectError("boom env-key", request=request)

    out = asyncio.run(_tool(handler).execute("q"))
    assert out == "Error: TinySearch request failed (ConnectError)"


def test_tinyfish_null_fields_keep_other_results(monkeypatch):
    monkeypatch.setenv("TINYFISH_API_KEY", "env-key")
    body = {"results": [None, {"title": None, "url": "https://example.org/x", "snippet": None}, PAYLOAD["results"][0]]}
    out = asyncio.run(_tool(lambda r: httpx.Response(200, json=body)).execute("q"))
    assert "1. \n   https://example.org/x" in out and "2. A" in out
