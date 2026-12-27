# caddy-proxy

Caddy with the [naive fork of forwardproxy](https://github.com/klzgrad/forwardproxy), running in Docker. The domain also serves a small static blog with a valid Let's Encrypt certificate. Requests with valid proxy credentials are tunneled as an HTTPS proxy; requests without them are handled by the site.

```
Browser + FoxyProxy --TLS 443, CONNECT + Proxy-Authorization--> Caddy --> forward_proxy --> Internet
Probe / visitor     --TLS 443, GET or CONNECT without auth----> Caddy --> file_server (site/)
```

- One published TCP port (`443/tcp`) plus `80/tcp` for ACME; HTTP/3 and UDP 443 are disabled.
- Without valid credentials, proxy requests get the site's normal response, never a `407`. `hide_ip` and `hide_via` strip identifying headers.
- The admin API is off and the `Server` header is removed.

## Optional services

TURN and the Telegram WEB proxy are independent optional per-host services controlled by
Ansible Vault flags, both disabled by default. Enable either, both or neither in the encrypted
host vars; there is no need to copy service `.example` files.

- **TURN:** UDP-only coturn via `turn_enabled`; publishes UDP `3478` and `49160-49179`. See
  [turn/README.md](turn/README.md).

  ```
  TURN client <--UDP 3478--> coturn <--relay UDP 49160-49179--> peer
  (relay range 49160-49179 is allocated server-side; flows are bidirectional)
  ```

- **Telegram WEB proxy:** `tproxy_enabled` runs `tproxy-server` plus an internal MTProxy behind a
  Caddy HTTPS base-path route, with no extra published ports. See
  [tproxy/README.md](tproxy/README.md).

  ```
  Telegram WEB client --HTTPS 443 /<base-path>/...--> Caddy --> tproxy-server (127.0.0.1:8080) --> internal MTProxy (127.0.0.1:2398) --> Telegram
  ```

## Requirements

- An Ubuntu host with SSH access and a public IPv4 address. The playbook's Docker installer supports Ubuntu; on other Linux distributions preinstall Docker Engine, the Compose plugin and `ufw` (missing `ufw` fails closed unless installed on Debian/Ubuntu).
- Ansible on your workstation (`ansible-playbook`, `ansible-vault`).
- A DNS `A` record for `proxy_domain` pointing directly at the host (DNS only; no CDN/HTTP proxy in front), with inbound TCP `80` and `443`.
- Ansible Vault password and, for an existing host, its existing inventory and encrypted host_vars.
- The published image supports **linux/amd64 only**; other architectures can build the optional `Dockerfile` with `docker build --pull -t urbaevmax/caddy-proxy:latest .`.

## Quickstart

Use the sample host alias `caddy-proxy-vps` from `ansible/inventory.example.ini`; replace it with your real inventory alias in every command.

### Existing host

Do not overwrite `ansible/inventory.ini` or recreate the Vault file. Reuse the existing encrypted `ansible/host_vars/<host>.yml` and edit it only with `ansible-vault edit ansible/host_vars/caddy-proxy-vps.yml`. Keep the existing `caddy-proxy` project name and `/opt/caddy-proxy` directory.

### New host

1. DNS: create the `A` record and wait for it to resolve from outside your network.
2. Inventory: copy the safe example without overwriting anything, then edit the host alias (`ansible/inventory.ini` is gitignored):

   ```sh
   cp -n ansible/inventory.example.ini ansible/inventory.ini
   # edit ansible/inventory.ini; SSH user/identity can come from ~/.ssh/config
   ```

3. Vault settings: create the vars file directly in encrypted form; never create plaintext first:

   ```sh
   ansible-vault create ansible/host_vars/caddy-proxy-vps.yml
   ```

   Use [ansible/host_vars/example.yml.example](ansible/host_vars/example.yml.example) as the template. Required keys are `proxy_domain`, `acme_email`, `proxy_user`, `proxy_password` and `probe_domain`. Generate `proxy_password` with `openssl rand -base64 32 | tr -d '/+='` and `probe_domain` with `echo "$(openssl rand -hex 8).localhost"`. Values must be non-placeholders in the documented safe character sets. Local `ansible/inventory.ini`, `ansible/host_vars/*`, `ansible/group_vars/*`, `.env`, `turn/.env` and `turn/credentials*` are ignored by git. Edit later with `ansible-vault edit ansible/host_vars/caddy-proxy-vps.yml`.

   Optional components are per-host flags in the same Vault file and are **disabled by default**:
   - `turn_enabled: false` — set `true` with `turn_public_ip`, `turn_user` and `turn_password`; see [turn/README.md](turn/README.md).
   - `tproxy_enabled: false` — set `true` with `tproxy_base_path`, `tproxy_secret`, `tproxy_token_key_b64` and `tproxy_public_ip`; see [tproxy/README.md](tproxy/README.md).

### Validate, then deploy (scoped)

Run from the repository root. `--tags validate` checks settings without changing the host; never pass passwords on the command line:

```sh
ansible-playbook -i ansible/inventory.ini ansible/playbook.yml --ask-vault-pass --limit caddy-proxy-vps --tags validate
ansible-playbook -i ansible/inventory.ini ansible/playbook.yml --ask-vault-pass --limit caddy-proxy-vps
```

The playbook writes the Caddy project to `/opt/caddy-proxy` (root-owned mode `0700`), copies only allowlisted assets (`Caddyfile`, `docker-compose.yml`, `site/`, plus optional component files), renders `/opt/caddy-proxy/.env` (`0600`, `no_log`), and starts or recreates Caddy with `docker compose up -d --pull always [--force-recreate]`. Existing `caddy_data` and `caddy_config` volumes are preserved. Do not rename the `caddy-proxy` project or run `docker compose down -v` if you need to keep them.

### UFW and SSH warning

The playbook manages `ufw` without resetting it and never changes default policies or existing rules. By design it opens SSH from **any** source address:

- On active UFW it prepends an all-source `22/tcp` allow rule and adds `80/tcp`, `443/tcp`, plus TURN UDP ports (`3478/udp`, `49160:49179/udp`) only when `turn_enabled` is true. It does not enable UFW or detect the live SSH port.
- On inactive UFW it reads the live SSH port from the fourth field of `SSH_CONNECTION` (fails closed if unknown), prepends allow rules for the unique `[22, live SSH port]` on TCP, adds the same service rules, then runs `ufw --force enable`.
- If `ufw` is missing, it installs it on Debian/Ubuntu via `apt`; elsewhere it fails closed.

Also allow the SSH port(s) in your cloud firewall/security group and restrict sources there. Docker publishes ports through its own iptables rules, which can bypass UFW `INPUT`; keep the cloud firewall as the source of truth or add a `DOCKER-USER` rule and test from outside. Check mode is safe, and allow rules are idempotent.

## Verify

From any machine (replace placeholders):

```sh
# Site is served
curl -I https://DOMAIN

# Without credentials: normal site response (not 407)
curl -v -x https://DOMAIN:443 https://ifconfig.me

# With credentials: returns the VPS IP. Curl prompts for the password;
# alternatively use --netrc-file with mode 600. Do not put passwords in shell history.
curl -x https://DOMAIN:443 --proxy-basic --proxy-user USER https://ifconfig.me

# Only the probe domain answers 407
curl -I -x https://DOMAIN:443 http://PROBE_DOMAIN
```

## Browser / FoxyProxy

1. Add an **HTTPS** proxy: hostname `DOMAIN`, port `443`, username and password.
2. Use **pattern** mode and proxy only the sites you need; add work/internal domains as direct. Browsing everything through one VPS looks less ordinary.
3. **Chrome:** after enabling the proxy open `http://PROBE_DOMAIN` once; that `407` makes the browser send credentials. Repeat after a browser restart. **Firefox:** FoxyProxy usually sends credentials up front; if sites do not load, do the same probe-domain step.

## Updates and rollback

- Site edits under `site/` do not need a restart.
- Rerun the scoped playbook after changing `Caddyfile`, `.env`, Vault values, or assets; it reconciles changed files and pulls the published image. On a host with optional components enabled, do not run standalone base-compose Caddy recreate commands; use the scoped playbook so sidecars/namespaces stay consistent.
- Disabling `tproxy_enabled` (`false`) and rerunning removes its managed route, sidecars and runtime files (see [tproxy/README.md](tproxy/README.md)). Disabling `turn_enabled` (`false`) stops TURN management without touching Caddy; manual teardown is `cd /opt/turn && docker compose down` plus closing UDP `3478` and `49160-49179` (see [turn/README.md](turn/README.md)).
- Local manual use: clone into a directory named `caddy-proxy`, copy `.env.example` to `.env` (mode `600`), fill it in, and run `docker compose up -d --pull always`; never use `docker compose down -v` if you need the volumes.

## Known limits

- **Tunneled TLS can be spotted by traffic analysis.** Sites opened through the proxy perform their own TLS handshake inside the outer TLS connection; record sizes and timing can be learned by DPI, and a plain browser setup has no padding. The [NaiveProxy client](https://github.com/klzgrad/naiveproxy) works with this server unchanged; configure its proxy URL with credentials via its config/private environment rather than shell history, then point FoxyProxy at SOCKS5 `127.0.0.1:1080`.
- **The VPS IP or its hosting provider's network can be blocked or throttled outright**, regardless of how the traffic looks. This setup does not protect against that.
- Optional tproxy is an upstream proof of concept; see [tproxy/README.md](tproxy/README.md) for its limits and caveats.
