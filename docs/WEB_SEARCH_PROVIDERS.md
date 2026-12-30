# Web search providers

The `web_search` tool uses the provider set in **Settings → Tools → Search Provider**, or `tools.web.search.provider` in the config file. The default is `brave`.

## TinyFish (TinySearch)

TinySearch is TinyFish's web search API built for agents.

1. Create an API key at [agent.tinyfish.ai](https://agent.tinyfish.ai/api-keys).
2. Set it in the environment that runs ShibaClaw:

   ```bash
   export TINYFISH_API_KEY=your-key
   ```

   Only `TINYFISH_API_KEY` is read. The shared search key in Settings is never sent to TinyFish, because it usually belongs to another provider.
3. Set the search provider to `tinyfish`.

Behavior:

- If `TINYFISH_API_KEY` is not set, searches fall back to DuckDuckGo and a warning is logged.
- ShibaClaw sends no location or language, so results default to the US in English ([TinySearch reference](https://docs.tinyfish.ai/tinysearch/api/search)).
- Queries are cut to 2,000 characters. Results follow `max_results` (default 5, never more than 10).
- Requests go only to `https://api.search.tinyfish.ai`, with the key in the `X-API-Key` header.

Privacy: each query is sent to TinyFish. TinyFish stores each search made with your key, including the query text and the results it returned, and you can list them with the [runs API](https://docs.tinyfish.ai/tinysearch/api/runs). The third parties it uses are on its [subprocessors page](https://trust.tinyfish.ai/subprocessors). Do not put secrets or personal data in search queries.

## SearchApi

[SearchApi](https://www.searchapi.io/docs/google) returns Google Search results.

1. Create an API key at [searchapi.io](https://www.searchapi.io).
2. Set it in the environment that runs ShibaClaw:

   ```bash
   export SEARCHAPI_API_KEY=your-key
   ```

   Only `SEARCHAPI_API_KEY` is read. The shared search key in Settings is never sent to SearchApi, because it usually belongs to another provider.
3. Set the search provider to `searchapi`.

Behavior:

- If `SEARCHAPI_API_KEY` is not set, searches fall back to DuckDuckGo and a warning is logged.
- ShibaClaw sends no location or language, so SearchApi's defaults apply.
- Each search reads one Google page, about 10 results. Results follow `max_results` (default 5, never more than 10).
- Google returns some links as `google.com/goto` redirects. They are kept as they are, with the real site added to the title, for example `Page title (example.com)`. `web_fetch` may not be able to read a page through such a link.
- Requests go only to `https://www.searchapi.io`, with the key in the `Authorization` header.

Privacy: each query is sent to SearchApi. Do not put secrets or personal data in search queries.
