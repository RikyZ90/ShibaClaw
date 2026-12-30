import asyncio
from types import SimpleNamespace

import httpx
import pytest

from shibaclaw.agent.tools.web import WebSearchTool

IMAGE = "data:image/png;base64,iVBORw0KGgo="
PAYLOAD = {
    "search_metadata": {"status": "Success"},
    "organic_results": [
        {
            "position": 1,
            "title": "A",
            "link": "https://example.org/a",
            "domain": "example.org",
            "snippet": "snippet a",
            "favicon": IMAGE,
            "thumbnail": IMAGE,
            "sitelinks": {"inline": [{"title": "deep", "thumbnail": IMAGE}]},
        },
        {
            "position": 2,
            "title": "B",
            "link": "https://www.google.com/goto?url=abc",
            "link_token": "token",
            "domain": "example.com",
            "snippet": "snippet b",
        },
        {"position": 3, "title": "C", "link": "https://example.org/c", "snippet": "snippet c"},
    ],
}


@pytest.fixture(autouse=True)
def _key(monkeypatch):
    monkeypatch.setenv("SEARCHAPI_API_KEY", "env-key")


def _tool(handler, key=""):
    cfg = SimpleNamespace(provider="searchapi", max_results=5, base_url="", resolve_api_key=lambda: key)
    tool = WebSearchTool(cfg)  # type: ignore[arg-type]
    tool._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return tool


def _search(status=200, body=None, **kwargs):
    return asyncio.run(_tool(lambda r: httpx.Response(status, json=body)).execute("q", **kwargs))


def test_searchapi_request_and_format():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, json=PAYLOAD)

    out = asyncio.run(_tool(handler, key="stored-brave-key").execute("shiba", count=2))
    req = seen[0]
    assert req.method == "GET" and req.url.host == "www.searchapi.io"
    assert dict(req.url.params) == {"engine": "google", "q": "shiba"}
    assert req.headers["Authorization"] == "Bearer env-key"
    assert "1. A\n   https://example.org/a\n   snippet a" in out
    assert "2. B (example.com)\n   https://www.google.com/goto?url=abc" in out
    assert "3. C" not in out


def test_searchapi_base64_images_never_reach_the_output():
    out = _search(body=PAYLOAD)
    assert "3. C" in out
    assert "data:image" not in out and "base64" not in out


def test_searchapi_settings_key_is_never_sent(monkeypatch):
    monkeypatch.delenv("SEARCHAPI_API_KEY")
    tool = _tool(lambda r: pytest.fail("SearchApi must not be called without a key"), key="stored-brave-key")

    async def ddg(query, n):
        return "ddg"

    tool._search_duckduckgo = ddg
    assert asyncio.run(tool.execute("q")) == "ddg"


@pytest.mark.parametrize(
    "body",
    [
        {"search_metadata": {"status": "Success"}, "error": "Google didn't return any results."},
        {"search_metadata": {"status": "Success"}},
    ],
)
def test_searchapi_no_results(body):
    assert _search(body=body) == "No results for: q"


@pytest.mark.parametrize(
    "status,text",
    [(400, "returned"), (401, "rejected the API key"), (429, "rate limit"), (500, "returned")],
)
def test_searchapi_http_errors(status, text):
    out = _search(status, {"error": "x"})
    assert out.startswith("Error:") and text in out and f"HTTP {status}" in out


@pytest.mark.parametrize(
    "body",
    [
        {"search_metadata": {"status": "Success"}, "error": "Something broke"},
        {"search_metadata": {"status": "Processing"}},
        {"search_metadata": {"status": "Success"}, "organic_results": {"title": "A"}},
        {},
        ["unexpected"],
    ],
)
def test_searchapi_failed_search_is_not_no_results(body):
    assert _search(body=body).startswith("Error: SearchApi")


@pytest.mark.parametrize("key", ["secret\r\nX-Evil: 1", "sécret-key", "secret key"])
def test_searchapi_bad_key_is_refused_without_echo(monkeypatch, key):
    monkeypatch.setenv("SEARCHAPI_API_KEY", key)
    out = asyncio.run(_tool(lambda r: pytest.fail("must not send")).execute("q"))
    assert out == "Error: the SearchApi API key contains characters that are not allowed"


@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout])
def test_searchapi_network_error_hides_details(error):
    def handler(request):
        raise error("boom env-key", request=request)

    out = asyncio.run(_tool(handler).execute("q"))
    assert out == f"Error: SearchApi request failed ({error.__name__})"


def test_searchapi_null_fields_keep_other_results():
    rows = [None, {"title": "no link"}, {"title": None, "link": "https://example.org/x", "snippet": None}]
    out = _search(body={**PAYLOAD, "organic_results": rows + PAYLOAD["organic_results"][:1]})
    assert "1. \n   https://example.org/x" in out and "2. A" in out
