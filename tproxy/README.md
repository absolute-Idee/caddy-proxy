# Optional Telegram WEB proxy relay (tproxy)

Optional per-host relay for the upstream Telegram WEB proxy proof of concept: it adds
`tproxy-server` and stock MTProxy behind the existing Caddy site, routing only one dedicated
base-path prefix for `proxy_domain` to the relay (upstream `BASE_PATH.md` Mode B). It is
**off by default** (`tproxy_enabled: false` adds no route, service or port); see the
[root README](../README.md) for shared host setup, UFW and volumes.

## Prerequisites

- Existing Caddy deployment for `proxy_domain` (DNS `A`, TCP 80/443, certificate) on an x86_64
  host supported by the playbook (Ubuntu; Docker Engine + Compose), or preinstalled Docker/Compose.
- Public unicast IPv4 egress (`tproxy_public_ip`) and outbound HTTPS for image pulls (Docker Hub)
  and runtime (`core.telegram.org`, Telegram middle-ends). No new published ports, DNS
  or UFW/cloud rules: relay/backend listen only inside Caddy's namespace.
## Per-host Vault settings

Add to encrypted `ansible/host_vars/<host>.yml` (template:
[example.yml.example](../ansible/host_vars/example.yml.example)); edit with `ansible-vault edit`.
Existing hosts: reuse the existing inventory/Vault file, never overwrite or recreate it, and keep
secrets out of plaintext, logs and command lines.

```yaml
tproxy_enabled: true
tproxy_base_path: your-site-slug
tproxy_secret: "REPLACE_WITH_32_LOWERCASE_HEX"
tproxy_token_key_b64: "REPLACE_WITH_BASE64_OF_32_RANDOM_BYTES="
tproxy_public_ip: 203.0.113.10  # replace with the host's actual egress IPv4
```

- `tproxy_base_path`: `/`-separated `[A-Za-z0-9][A-Za-z0-9_-]*` segments, max 128 chars, no leading/trailing slash, no case-insensitive collision with top-level `site/` entries; changing it invalidates links and sessions.
- `tproxy_secret`: 32 lowercase hex chars, optional `dd` prefix, non-placeholder (`openssl rand -hex 16`).
- `tproxy_token_key_b64`: base64 of exactly 32 random bytes (`openssl rand -base64 32`), persistent across restarts/upgrades; no server-side generation; rotation invalidates sessions.
- `tproxy_public_ip`: public unicast IPv4 for MTProxy `--nat-info <local>:<public>`. Replace the documentation example `203.0.113.10` with the host's actual public egress IPv4 address.

Runtime files under `/opt/caddy-proxy/tproxy/runtime` are private: `config.json`/`profiles.json`/`token.key` mode `0400` UID `10001`; `mtproxy_secret` mode `0400` UID `10002`; `routes/` mode `0700` UID `10002`. Secrets use `no_log`/`diff: false`, not `.env`, images or logs; stock MTProxy still exposes its secret in `-S` process arguments (upstream limit).

## Enable: validate, then deploy

Use the real inventory alias (example `caddy-proxy-vps`); scope production runs to the host and
never put passwords on the command line.

Validate only; this does not change the host:

```sh
ansible-playbook -i ansible/inventory.ini ansible/playbook.yml --ask-vault-pass --limit caddy-proxy-vps --tags validate
```

Then deploy separately:

```sh
ansible-playbook -i ansible/inventory.ini ansible/playbook.yml --ask-vault-pass --limit caddy-proxy-vps
```

The playbook validates values and collisions, pulls the Caddy, `tproxy-server` and `mtproxy` images from Docker Hub, starts Caddy with `docker-compose.tproxy.yml`, then sidecars, waiting for `/healthz`, `/readyz` and MTProxy `/stats`. Sidecars use `network_mode: service:caddy`, publish no ports, and run read-only with `cap_drop: ALL` and `no-new-privileges`. Caddy does not depend on the relay, so the site stays available if the relay fails; do not run standalone base-compose Caddy recreate commands on an enabled host.

## Client settings (Telegram Desktop WEB)

Use a WEB-capable Telegram client (upstream proof of concept; Telegram Desktop is the reference client, Android/iOS experimental).

- **Proxy server:** `DOMAIN/SLUG` (domain + `tproxy_base_path`; no scheme, port, query or fragment).
- **Proxy secret:** plain 32-hex `tproxy_secret` from Vault.
- After connecting, send a test message in Telegram through the proxy to confirm traffic works.
- Shareable links under a base path use the marked `0x70` base64url secret form from upstream `BASE_PATH.md`; never paste links, bridge URLs or secrets into logs or test commands. `t.me/webproxy` may not be registered yet; open `tg://webproxy` directly.

## Verification

Replace placeholders; site checks are external, host readiness is on the server:

```sh
curl -sI https://DOMAIN/                # normal site
curl -sI https://DOMAIN/SLUG/           # prefix served by public site stack
curl -sI https://DOMAIN/SLUG            # bare /SLUG is normal site
curl -sI https://DOMAIN/api/v1/session  # outside prefix is normal site
docker compose -f /opt/caddy-proxy/docker-compose.yml -f /opt/caddy-proxy/docker-compose.tproxy.yml \
  exec -T tproxy-server /bin/sh -c 'curl -fsS http://127.0.0.1:8081/healthz && curl -fsS http://127.0.0.1:8081/readyz'
```

Backend/admin ports (`8080`, `8081`, `2398`, `8888`) must not be reachable externally; the site
should stay available if both tproxy sidecars stop.

## Troubleshooting

- **`/readyz` 503/connection refused:** inspect `docker compose -f /opt/caddy-proxy/docker-compose.yml -f /opt/caddy-proxy/docker-compose.tproxy.yml logs mtproxy tproxy-server`; check `routes/` files and that MTProxy listens on `127.0.0.1:2398`; a TCP connect alone is not MTProxy health.
- **Streams stall; MTProxy logs `Disconnected from RPC Middle-End`:** `tproxy_public_ip` is not the egress IPv4 Telegram sees, or the host address changed; fix Vault and rerun the scoped deploy.
- **Startup/permission errors:** check runtime owners/modes and that `token.key` is exactly 32 bytes; let the playbook render files, do not generate by hand.
- **WebView shows public site or fails:** verify client hostname, base path and secret match the profile and the base path does not collide with `site/`.

## Rollback

Set `tproxy_enabled: false` in encrypted host_vars (edit with `ansible-vault edit ansible/host_vars/caddy-proxy-vps.yml`) and rerun the scoped deploy. The playbook removes the tproxy sidecars, route, overlay and runtime files, then reconciles base Caddy without the prefix. Existing site, TURN and volumes are unaffected. Restore previous Vault values and rerun to roll back config; base-path or secret changes require new client links.

## Caveats and upstream details

- Upstream proof of concept, not production hardening or an undetectability guarantee. Mode B has two response stacks on one host, comparable once the prefix is known; the base path is not authorization. Traffic analysis, IP/provider blocking and scanning remain possible.
- Docker host root or anything sharing Caddy's namespace can reach loopback listeners; keep host access private. `public_dir` uses the same site mount, but the relay's Go static handler may differ from Caddy in headers/404 details.

Advanced details: upstream [BASE_PATH.md](https://github.com/telegramdesktop/tproxy-server/blob/c8adb8b7c6b7fc46c12ae3acb68be9070c26a8e8/BASE_PATH.md), [tproxy-server docs](https://github.com/telegramdesktop/tproxy-server/tree/c8adb8b7c6b7fc46c12ae3acb68be9070c26a8e8) and [MTProxy](https://github.com/TelegramMessenger/MTProxy/tree/f36d8af769ffaeac36978d38c2c0f6d1104c2137). Pinned commits/checksums live in `tproxy/build/Dockerfile.*`.
