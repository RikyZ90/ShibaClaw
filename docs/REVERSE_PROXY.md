# Reverse proxy deployment

Put the ShibaClaw WebUI behind an HTTPS reverse proxy when it must be reached
from another machine. The proxy should be the only public entry point.

## What to proxy

| Port or path | Purpose | Public? |
|---|---|---|
| `127.0.0.1:3000` | WebUI HTTP, API, static files and `/ws` | Proxy this port |
| `127.0.0.1:19999` | Gateway HTTP used by ShibaClaw components | No |
| `127.0.0.1:19998` | Gateway WebSocket used by the WebUI backend | No |

The browser uses same-origin HTTP requests under `/api/` and a same-origin
WebSocket at `/ws`. Serve ShibaClaw at the root of a dedicated hostname, such
as `https://shiba.example.com`; a subpath such as `/shibaclaw/` is not
supported because the frontend and OAuth callbacks use root-relative paths.

For a native installation, keep the application on loopback:

```bash
shibaclaw web --host 127.0.0.1 --port 3000 --with-gateway
```

The supplied `docker-compose.yml` already publishes ports `3000`, `19999` and
`19998` on host loopback only. Proxy host port `3000` and do not change the
gateway port bindings to public addresses. If the proxy is in another
container, attach it to a private Docker network and address
`shibaclaw-web:3000` there instead of publishing the gateway ports.

## Nginx

Create the WebSocket connection map in the `http` context (usually in
`nginx.conf`), then add the site configuration below. Replace the hostname and
certificate paths.

```nginx
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

server {
    listen 80;
    listen [::]:80;
    server_name shiba.example.com;
    return 301 https://$host$request_uri;
}

server {
    listen 443 ssl http2;
    listen [::]:443 ssl http2;
    server_name shiba.example.com;

    ssl_certificate /etc/letsencrypt/live/shiba.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/shiba.example.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    # Adjust for the largest file that users may upload to the knowledge base.
    client_max_body_size 100m;

    location = /ws {
        proxy_pass http://127.0.0.1:3000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $connection_upgrade;
        proxy_set_header Host shiba.example.com;
        proxy_set_header X-Forwarded-Host shiba.example.com;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }

    location / {
        proxy_pass http://127.0.0.1:3000;
        proxy_http_version 1.1;
        proxy_set_header Host shiba.example.com;
        proxy_set_header X-Forwarded-Host shiba.example.com;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;

        # Avoid delaying streamed responses. ShibaClaw currently uses /ws for
        # browser realtime traffic, but these settings are also correct for
        # an HTTP/SSE stream supplied by an extension or future release.
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 3600s;
    }
}
```

Use a default server that rejects unknown hostnames if this Nginx instance
serves other sites. The fixed upstream `Host` above also prevents an arbitrary
client-supplied host from being used in an OAuth callback URL.

Validate and reload Nginx after the certificate exists:

```bash
sudo nginx -t
sudo systemctl reload nginx
```

## Caddy

Caddy obtains and renews a public certificate automatically when the hostname
has public DNS pointing at the server and ports 80 and 443 can reach Caddy.

```caddyfile
shiba.example.com {
    reverse_proxy 127.0.0.1:3000 {
        # Send HTTP streaming/SSE data immediately instead of buffering it.
        flush_interval -1
    }
}
```

Caddy's `reverse_proxy` supports WebSocket upgrades and sets the standard
`X-Forwarded-For`, `X-Forwarded-Proto` and `X-Forwarded-Host` headers by
default. A site address containing the exact hostname also provides the host
boundary; do not replace it with a catch-all address on a public server.

Validate and reload the configuration:

```bash
caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy
```

## Security and forwarded headers

- Leave WebUI authentication enabled. It is enabled by default; do not set
  `SHIBACLAW_AUTH=false` on a remotely reachable deployment. TLS protects the
  login token and WebSocket authentication message in transit.
- Expose only proxy ports 80/443. Keep port `3000` reachable only by the proxy,
  and keep gateway ports `19999` and `19998` private.
- ShibaClaw does not install Starlette `TrustedHostMiddleware`, so enforce the
  allowed hostname at the proxy and pass one canonical `Host` value upstream.
- Uvicorn processes proxy headers only from trusted peers. A same-host native
  proxy connecting over `127.0.0.1` matches Uvicorn's default trust boundary.
  For a containerized or multi-hop proxy, set Uvicorn's
  `FORWARDED_ALLOW_IPS` environment variable on `shibaclaw-web` to the exact
  proxy IP or private proxy subnet. Do not use `*` unless untrusted clients
  cannot reach the WebUI listener.
- The public scheme and host matter because WebUI OAuth flows build callback
  URLs from the request. Preserve `Host` and `X-Forwarded-Proto` as shown. If
  OpenRouter still receives the wrong callback base, set
  `SHIBACLAW_OPENROUTER_CALLBACK_BASE_URL=https://shiba.example.com`.
- ShibaClaw's browser UI is same-origin and needs no reverse-proxy CORS
  headers. Do not add `Access-Control-Allow-Origin: *`. The current server
  reads `SHIBACLAW_CORS_ORIGINS` for its non-loopback bind warning, but does
  not install CORS middleware, so that variable is not a host or origin access
  control.
- The public realtime endpoint is `/ws`, not SSE. Nginx buffering and Caddy's
  flush interval are configured above so HTTP streaming is not delayed, but
  ShibaClaw currently has no public inbound SSE endpoint to route separately.

After deployment, open `https://shiba.example.com`, sign in, and confirm in
the browser's network tools that `/ws` receives status `101 Switching
Protocols`. A quick HTTP check is:

```bash
curl -fsS https://shiba.example.com/api/auth/status
```
