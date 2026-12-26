# caddy-proxy

Caddy with the [naive fork of forwardproxy](https://github.com/klzgrad/forwardproxy), running in Docker. To everyone else the domain is a small static blog with a valid Let's Encrypt certificate. Requests with the right proxy credentials are tunneled as an HTTPS proxy.

```
Browser + FoxyProxy --TLS 443, CONNECT + Proxy-Authorization--> Caddy --> forward_proxy --> Internet
Probe / visitor     --TLS 443, GET or CONNECT without auth----> Caddy --> file_server (site/)
```

- One port (443/tcp), a real domain and a real certificate. The outer TLS handshake is your browser's own.
- `probe_resistance`: without valid credentials, proxy requests get the website's normal response, never a `407`. `hide_ip` and `hide_via` strip identifying headers.
- HTTP/3 is disabled and UDP 443 is not published.
- The admin API is off, and the `Server` header is removed.

## Layout

| Path | Purpose |
| --- | --- |
| `Dockerfile` | Optional local build of Caddy with `forwardproxy@naive` via xcaddy |
| `docker-compose.yml` | Runs the published `urbaevmax/caddy-proxy:latest` image on ports 80 and 443/tcp with persistent `caddy_data`/`caddy_config` volumes |
| `Caddyfile` | Proxy + static site config, values come from `.env` |
| `.env.example` | Template for domain, email, proxy credentials and probe domain (no TURN vars) |
| `site/` | The fake website. Edit freely; it's mounted read-only. |
| `ansible/` | Playbook, safe example inventory, Docker installer, templates and Vault workflow |
| `turn/` | Optional UDP-only coturn assets, env/credentials examples and docs |

## Deploy

The supported deployment uses Ansible and installs the Caddy project in
`/opt/caddy-proxy`. The default Compose project name is `caddy-proxy`, which
preserves the `caddy_data` and `caddy_config` volumes used by an existing
default-project deployment. No certbot is installed or used: Caddy obtains and
renews its own certificate.

1. **DNS.** Create an A record for your domain pointing at the VPS IP. DNS only: no Cloudflare orange cloud or other CDN proxying.

2. **Inventory.** Copy the safe example and edit the host alias (the example
   inventory is tracked; `ansible/inventory.ini` is gitignored):

   ```sh
   cp ansible/inventory.example.ini ansible/inventory.ini
   # edit ansible/inventory.ini; user/identity can come from ~/.ssh/config
   ```

3. **Vault-encrypted per-host settings.** Create the vars file directly in
   encrypted form; do not create plaintext first:

   ```sh
   ansible-vault create ansible/host_vars/<host>.yml
   ```

   Fill in these required values (see `ansible/host_vars/example.yml.example`):

   ```yaml
   proxy_domain: your-real-domain.net
   acme_email: ops@your-real-domain.net
   proxy_user: proxy-ops
   proxy_password: "REPLACE_WITH_LONG_RANDOM_32_BYTE_VALUE"
   probe_domain: REPLACE_WITH_RANDOM_HEX.localhost
   ```

   Generate values with `openssl rand -base64 32 | tr -d '/+='` for
   `proxy_password` and `echo "$(openssl rand -hex 8).localhost"` for
   `probe_domain`. Edit later with
   `ansible-vault edit ansible/host_vars/<host>.yml`. Keep real credentials and
   private inventory out of plaintext files and commits; local
   `ansible/inventory.ini`, `ansible/host_vars/*`, `ansible/group_vars/*`,
   `.env`, `turn/.env` and `turn/credentials*` are ignored by git.

   Optional TURN is configured per host in the same file: `turn_enabled` is
   `false` by default; set it to `true` with `turn_public_ip`, `turn_user` and
   `turn_password`. See [turn/README.md](turn/README.md).

4. **Run the playbook** from the repository root:

   ```sh
   ansible-playbook -i ansible/inventory.ini ansible/playbook.yml --ask-vault-pass
   ```

   Before any mutation the playbook validates `proxy_domain`, `proxy_user`,
   `proxy_password`, `probe_domain` (must end in `.localhost`) and `acme_email`;
   values must be non-placeholders using the documented safe character sets so
   they cannot break `.env`/Caddyfile interpolation. It installs Docker Engine
   and the Compose plugin via `ansible/docker-install.sh` if missing.

   The playbook also manages UFW without resetting it. By design it opens SSH
   from any source address: it prepends `22/tcp` from any source whenever UFW
   is active or inactive, and when UFW is inactive it also prepends the live
   SSH port detected from `SSH_CONNECTION` from any source (unique ports, so
   `22` is not duplicated). Use the cloud firewall/security group or other SSH
   hardening to restrict sources. It checks for `ufw` and, on Debian/Ubuntu
   hosts only, installs it with `ansible.builtin.apt` when missing (on other
   platforms a missing `ufw` fails closed). It reads `ufw status` with
   `LC_ALL=C` and fails closed if the status is an error or neither
   `Status: active` nor `Status: inactive`.
   - **UFW already active:** it prepends an all-source `22/tcp` SSH allow
     rule, then adds allow rules for `80/tcp` and `443/tcp` (plus `3478/udp`
     and `49160:49179/udp` only when `turn_enabled` is true). It does not
     enable UFW, detect the live SSH port, or change existing rules/policies.
   - **UFW inactive:** it reads the live server SSH port from the fourth field
     of `SSH_CONNECTION` on the remote host (`become: false`), requires a
     numeric port in `1..65535`, and fails before changing anything if the
     port is unknown. It then prepends all-source allow rules for the unique
     ports `[22, live SSH port]` (`ufw prepend allow <port>/tcp`), so they are
     evaluated before pre-existing deny rules and `22/tcp` is not duplicated
     when the live port is also 22. It seeds the same `80/tcp`, `443/tcp` and
     (when enabled) TURN rules, and runs `ufw --force enable`. Existing rules,
     other ports, and default policies are preserved; the playbook never runs
     `ufw reset`.

   Allow rules are idempotent (changed only on `Rule inserted`/`Rule added`/
   `Rules updated`, not `Skipping ...`), and check mode is safe: status and
   the SSH port are read without changing the host, while install/allow/
   enable changes are skipped (in check mode when `ufw` is still absent,
   status-dependent UFW tasks are skipped instead of failing). Ensure your
   cloud firewall/security group also permits the SSH ports you use (`22` and
   any live SSH port), especially when UFW was previously inactive. Docker
   publishes ports through its own iptables rules, which can bypass UFW
   `INPUT` rules; keep the cloud firewall as the source of truth or add a
   `DOCKER-USER` rule and verify from outside the host. It copies only
   allowlisted assets (`Caddyfile`, `docker-compose.yml`, `site/`) to `/opt/caddy-proxy`
   (root-owned directory mode `0700`), renders `/opt/caddy-proxy/.env` from
   Vault (mode `0600`, `no_log`), and starts or force-recreates Caddy on
   changed assets/settings with `docker compose up -d --pull always
   [--force-recreate]`, pulling the published `urbaevmax/caddy-proxy:latest`
   image. Existing Caddy project volumes are preserved.

   The published image supports **linux/amd64 only**.

   For a manual local deployment instead of Ansible, clone into a directory
   named `caddy-proxy` (so the default project name stays `caddy-proxy`), copy
   `.env.example` to `.env` (mode `600`), fill it in, and run
   `docker compose up -d --pull always`; don't run `docker compose down -v` if
   you need to keep `caddy_data`. On non-amd64 hosts, or to build the image
   yourself, use the optional `Dockerfile`:
   `docker build -t urbaevmax/caddy-proxy:latest .` before
   `docker compose up -d` (Compose uses the image and does not build
   automatically).

5. **Verify** (from any machine, replace the placeholders):

   ```sh
   # 1. The site is served
   curl -I https://DOMAIN

   # 2. Without credentials the proxy is invisible: curl reports
   #    "CONNECT tunnel failed, response 308" (the file server's redirect), never 407
   curl -v -x https://DOMAIN:443 https://ifconfig.me

   # 3. With credentials you get the VPS IP
   curl -x https://DOMAIN:443 -U 'USER:PASS' https://ifconfig.me

   # 4. Only the probe domain returns 407
   curl -I -x https://DOMAIN:443 http://PROBE_DOMAIN
   ```

Updating the site doesn't need a restart. Changes to `Caddyfile` or `.env` need
`docker compose up -d --force-recreate` in `/opt/caddy-proxy` when done manually;
the playbook does this automatically when rendered assets or `.env` change. To
pick up a newer published image, run
`docker compose pull && docker compose up -d --force-recreate` (or rerun the
playbook, which uses `--pull always`). If you built the optional `Dockerfile`
locally, rebuild with
`docker build --pull --no-cache -t urbaevmax/caddy-proxy:latest . && docker compose up -d --force-recreate`.

## FoxyProxy

1. Add a proxy: type **HTTPS**, hostname `DOMAIN`, port `443`, plus your username and password.
2. Use **pattern** mode and add only the sites you need through the proxy, rather than "proxy everything". Normal browsing volume to the VPS looks less unusual. Add any work or internal domains as direct.
3. **Chrome:** after enabling the proxy, open `http://PROBE_DOMAIN` once. That's the only URL that answers with `407`, which makes the browser send your credentials. They're cached until the browser restarts, so repeat after a restart.
   **Firefox:** FoxyProxy usually sends the credentials up front. If proxied sites don't load, do the same probe-domain step.

## Optional UDP TURN relay

An opt-in, per-host coturn relay can run on the same VPS as a separate Compose
project named `caddy-proxy-turn` in `/opt/turn`. It is UDP-only: it publishes
only UDP `3478` and UDP `49160-49179`, uses `turn:DOMAIN:3478?transport=udp`,
and does not use TLS, certificates, certbot, or Caddy's proxy credentials. It
does not change Caddy; `turn_enabled` defaults to `false` and skips all TURN
tasks, including `/opt/turn`, when false. Setting `turn_enabled: false` and
rerunning skips TURN management without touching Caddy; manual teardown is
`cd /opt/turn && docker compose down` plus closing UDP `3478` and
`49160-49179` in UFW/cloud firewall. See [turn/README.md](turn/README.md) for
Vault settings, manual local usage, firewall/cloud rules (including the
Docker/UFW caveat), verification, rotation, disabling/rollback, and migration.

## Migration from earlier TLS TURN versions (before updating)

The earlier Caddy TURN profile and the old standalone ACME mode are removed. If
you deployed either one, migrate **before** updating to this version:

1. Stop and remove old TURN containers so their overlapping relay ports and old
   TLS port are released. From the old project root (only if using that mode):
   `docker compose --profile turn rm -sf turn turn-cert-sync`. For the old
   standalone mode, from its `turn/standalone` directory:
   `docker compose down` (do not add `-v` yet if you want to inspect volumes).
   Old containers used fixed names (`turn`, `turn-cert-sync`, `acme`), so the
   new project's `--remove-orphans` will not remove them for you.
2. Preserve Caddy data and its Compose project: do not run
   `docker compose down -v` on the Caddy stack and do not replace the
   `caddy-proxy` project name/volumes. Record the proxy values currently in
   `/opt/caddy-proxy/.env` in Vault before the playbook renders that file.
3. Update firewall rules. Old rules allowed TCP `5349` and UDP
   `49160-49260`; remove `5349/tcp` and `49160:49260/udp` manually from UFW
   and the cloud security group, then allow UDP `3478` and UDP `49160-49179`
   for the new relay. The playbook only adds allow rules and never runs
   `ufw reset` or removes rules, so stale rules stay until removed manually:
   on an active UFW it prepends an all-source `22/tcp` SSH rule and adds the
   Caddy/TURN rules, and on an inactive UFW it prepends all-source allow rules
   for the unique ports `[22, live SSH port]` from `SSH_CONNECTION` (failing
   closed if unknown), seeds the same rules, then runs `ufw --force enable`.
   Update the cloud firewall yourself (and see the Docker/UFW caveat above).
   Relay ports `49160-49179` overlap the old range, which is why old containers
   must be removed first.
4. After the old containers are gone, remove the obsolete file
   `/opt/turn/cert-sync.sh` if present, and remove unused old certificate volumes
   (for example the old `turn_certs` volume or standalone ACME volume) only if
   you no longer need them. Keep `caddy_data`/`caddy_config`.
5. Re-run the playbook with the new Vault settings. Old TURN variables in a
   manual root `.env` are obsolete; TURN now uses `turn/.env` (or `/opt/turn/.env`
   rendered from `proxy_domain` and `turn_public_ip`) and `turn/credentials`.

## Known limits

- **Tunneled TLS can be spotted by traffic analysis.** Sites you open through the proxy run their own TLS handshake inside the outer TLS connection. The sizes and timing of those records follow a recognizable pattern, which DPI can learn to detect. A plain browser setup has no padding against this. The [NaiveProxy client](https://github.com/klzgrad/naiveproxy) does, and works with this server unchanged: run `naive --listen=socks://127.0.0.1:1080 --proxy=https://USER:PASS@DOMAIN` and point FoxyProxy at SOCKS5 `127.0.0.1:1080`.
- **The VPS IP or its hosting provider's network can be blocked or throttled outright**, regardless of how the traffic looks. This setup doesn't protect against that.
