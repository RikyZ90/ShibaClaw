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
gateway port bindings to public addresses. For a host-installed proxy in front
of the Compose deployment, the WebUI sees the Docker bridge gateway (or
`docker-proxy`) as its peer, not `127.0.0.1`. Find the Compose network gateway
with:

```bash
docker network inspect <project>_default --format '{{(index .IPAM.Config 0).Gateway}}'
```

Set `FORWARDED_ALLOW_IPS` on `shibaclaw-web` to that exact address so Uvicorn
accepts `X-Forwarded-Proto`; otherwise OAuth callback URLs can incorrectly use
`http://`. Uvicorn's default loopback trust applies only to a native install.
If the proxy is in another container, attach it to a private Docker network and
address `shibaclaw-web:3000` there instead of publishing the gateway ports.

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

## Traefik

For a host-installed Traefik, use the file provider. The static configuration
defines the listeners and redirects HTTP to HTTPS.

```yaml
entryPoints:
  web:
    address: ":80"
    http:
      redirections:
        entryPoint:
          to: websecure
          scheme: https
          permanent: true
  websecure:
    address: ":443"

providers:
  file:
    filename: /etc/traefik/shibaclaw-dynamic.yml
    watch: true

api:
  dashboard: false
```

Put the router, service and certificate in
`/etc/traefik/shibaclaw-dynamic.yml`:

```yaml
http:
  routers:
    shibaclaw:
      rule: "Host(`shiba.example.com`)"
      entryPoints:
        - websecure
      service: shibaclaw
      tls: {}
  services:
    shibaclaw:
      loadBalancer:
        passHostHeader: true
        servers:
          - url: "http://127.0.0.1:3000"

tls:
  certificates:
    - certFile: /etc/letsencrypt/live/shiba.example.com/fullchain.pem
      keyFile: /etc/letsencrypt/live/shiba.example.com/privkey.pem
```

Traefik handles WebSocket upgrades automatically. The `Host` rule is the host
boundary, and `passHostHeader: true` preserves the public host. The file
certificate can be replaced with a `certResolver` on the router and an ACME
resolver in the static configuration.

For Docker Compose, save the following as `docker-compose.override.yml` next
to the supplied `docker-compose.yml`. Compose loads and merges this file
automatically. The `environment` map is merged with the existing WebUI
environment instead of replacing it. The `!reset` tag requires Docker Compose
2.24 or later and removes the existing host publication for port `3000`.
With an older Compose release, delete the `ports` entry from
`shibaclaw-web` in `docker-compose.yml` instead.

```yaml
services:
  shibaclaw-web:
    ports: !reset []
    environment:
      FORWARDED_ALLOW_IPS: "172.30.0.2"
    networks:
      - default
      - shibaclaw-proxy
    labels:
      - "traefik.enable=true"
      - "traefik.docker.network=shibaclaw-proxy"
      - "traefik.http.routers.shibaclaw.rule=Host(`shiba.example.com`)"
      - "traefik.http.routers.shibaclaw.entrypoints=websecure"
      - "traefik.http.routers.shibaclaw.tls.certresolver=letsencrypt"
      - "traefik.http.services.shibaclaw.loadbalancer.server.port=3000"
      - "traefik.http.services.shibaclaw.loadbalancer.passhostheader=true"

  traefik:
    image: traefik:v3.8
    command:
      - "--entrypoints.web.address=:80"
      - "--entrypoints.web.http.redirections.entrypoint.to=websecure"
      - "--entrypoints.web.http.redirections.entrypoint.scheme=https"
      - "--entrypoints.websecure.address=:443"
      - "--providers.docker=true"
      - "--providers.docker.exposedbydefault=false"
      - "--certificatesresolvers.letsencrypt.acme.email=admin@example.com"
      - "--certificatesresolvers.letsencrypt.acme.storage=/acme/acme.json"
      - "--certificatesresolvers.letsencrypt.acme.httpchallenge.entrypoint=web"
    ports:
      - "80:80"
      - "443:443"
    volumes:
      - "/var/run/docker.sock:/var/run/docker.sock:ro"
      - "traefik-acme:/acme"
    networks:
      shibaclaw-proxy:
        ipv4_address: 172.30.0.2
      traefik-public:

networks:
  shibaclaw-proxy:
    name: shibaclaw-proxy
    internal: true
    ipam:
      config:
        - subnet: 172.30.0.0/24
          ip_range: 172.30.0.128/25
  traefik-public:

volumes:
  traefik-acme:
```

Traefik reaches `shibaclaw-web:3000` only through `shibaclaw-proxy`; do not
publish container port `3000`. The WebUI stays on the Compose `default`
network, where the application resolves the existing `shibaclaw-gateway`
service name. Adding `shibaclaw-proxy` does not replace that network or change
the gateway connection. `traefik-public` gives Traefik outbound access for
ACME without attaching it to the gateway network. The browser still uses the
public HTTPS host, while the gateway ports `19999` and `19998` retain their
existing loopback-only host bindings. The IPAM range assigns dynamic service
addresses only from `172.30.0.128/25`, keeping Traefik's pinned `.2` address
available regardless of container startup order. Docker discovery supplies
the private service address, and `FORWARDED_ALLOW_IPS` permits the WebUI to
accept Traefik's forwarded headers. Traefik passes the `/ws` WebSocket upgrade
without extra configuration; see [Verified setups](#verified-setups).

Mounting the Docker socket gives Traefik root-equivalent control of the Docker
host even when the mount is read-only. Protect access to the Traefik container.
Use Traefik's file provider instead of the Docker provider if the socket is not
acceptable in your environment.

## Security and forwarded headers

- `/api/auth/setup` is under the public `/api/auth/` prefix and creates the
  administrator account for its first caller. Create the administrator before
  the hostname is reachable from untrusted networks: open
  `http://127.0.0.1:3000` on the host, use an SSH tunnel such as
  `ssh -L 3000:127.0.0.1:3000 host`, or keep the proxy restricted to trusted
  clients until setup is complete.
- Leave WebUI authentication enabled. It is enabled by default; do not set
  `SHIBACLAW_AUTH=false` on a remotely reachable deployment. TLS protects the
  login token and WebSocket authentication message in transit.
- Expose only proxy ports 80/443. Keep port `3000` reachable only by the proxy,
  and keep gateway ports `19999` and `19998` private.
- ShibaClaw does not install Starlette `TrustedHostMiddleware`, so enforce the
  allowed hostname at the proxy and pass one canonical `Host` value upstream.
- Uvicorn processes proxy headers only from trusted peers. A same-host proxy
  connecting to a native install over `127.0.0.1` matches Uvicorn's default
  trust boundary. A host-installed proxy connecting to the Docker-published
  WebUI port must instead set `FORWARDED_ALLOW_IPS` on `shibaclaw-web` to the
  Compose network gateway shown above. For another containerized or multi-hop
  proxy, set it to the exact proxy IP or private proxy subnet. Do not use `*`
  unless untrusted clients cannot reach the WebUI listener.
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

## Verified setups

The native examples were tested on macOS 26.6.2 on Apple silicon with
ShibaClaw 1.1.11 (commit `d6d9fdd`), Python 3.13.18, Google Chrome
159.0.8154.113,
Nginx 1.31.11, Caddy v2.11.9 and Traefik 3.8.3.

Each native proxy was checked for a valid HTTPS chain and hostname, an HTTP to
HTTPS redirect, first-run admin setup through the proxy on a private test host,
a fresh login, rejection of an unauthenticated API request and WebSocket, an
authenticated chat reply from a local OpenAI-compatible provider, and
automatic `/ws` reconnection after the proxy was stopped for five seconds and
restarted. The reconnect check sent a second chat message without reloading
the page.

The local test replaced `shiba.example.com` with `shiba.test`, used a local CA
and certificate instead of a public certificate or ACME, and used unprivileged
local ports instead of ports 80 and 443. Public ACME issuance was not verified.
The host-installed-proxy-to-Docker-published-port path described above was not
covered by these verified setups.

The Docker Compose Traefik example was tested on a GitHub Actions
`ubuntu-latest` runner (Ubuntu 26.04.1) with Docker 29.4.2, Docker Compose
v5.1.3, the `traefik:v3.8` image (Traefik 3.8.3), Google Chrome 159.0.8154.58
and a ShibaClaw image built with the repository `Dockerfile` from the
application code of commit `d6d9fdd`. It ran the same checks as
the native setups on ports 80 and 443, stopping and starting the `traefik`
container for the reconnect check. It also confirmed that `shibaclaw-web` had
no host port, that gateway ports `19999` and `19998` were bound only to
`127.0.0.1`, and that Traefik had the pinned address `172.30.0.2` matching
`FORWARDED_ALLOW_IPS`. The test replaced the ACME resolver with a local
certificate loaded through Traefik's file provider and added a local
OpenAI-compatible provider container; ACME issuance was not verified.

## Post-deployment checklist

1. Before allowing untrusted network access, complete first-run administrator
   setup locally, through an SSH tunnel, or with the proxy restricted to
   trusted clients.
2. Validate the certificate chain and hostname from a client machine.
3. Confirm HTTP redirects to HTTPS where configured, then open a fresh session
   and log in.
4. Confirm an unauthenticated API request and WebSocket are refused.
5. Send a chat message and receive an authenticated assistant reply.
6. Confirm `/ws` receives `101 Switching Protocols`.
7. Restart the proxy and confirm the UI reconnects without a page reload, then
   send another chat message. A `101` response alone is not sufficient.

For example, an HTTPS status check is:

```bash
curl -fsS https://shiba.example.com/api/auth/status
```
