# Optional UDP TURN relay

This is an opt-in coturn relay for a single public IPv4 Linux VPS running the
Caddy HTTPS proxy. TURN is **UDP-only**: it publishes only UDP `3478` and the
UDP relay range `49160-49179`, and clients use
`turn:DOMAIN:3478?transport=udp`. It does not use TLS, DTLS, certificates,
certbot, ACME, or Caddy's `forward_proxy` credentials, and it does not change
Caddy behavior.

TURN is a separate Compose project in `/opt/turn` named `caddy-proxy-turn`
(Ansible-managed), or run from this `turn/` directory for local/manual use. It
does not depend on `/opt/caddy-proxy`. Per host, `turn_enabled` defaults to
`false`; when false or unset the playbook skips all TURN tasks and does not
touch `/opt/turn`.

## Configure in Vault (Ansible)

Put per-host settings in an Ansible Vault-encrypted `host_vars` file created
directly in encrypted form, for example `ansible/host_vars/<host>.yml`:

```sh
ansible-vault create ansible/host_vars/<host>.yml
```

Fill in:

```yaml
turn_enabled: true
turn_public_ip: 203.0.113.10    # replace with this host's public unicast IPv4
                               # (private/loopback/documentation ranges rejected)
turn_user: relay-ops           # 3-64 chars from A-Za-z0-9._-
turn_password: "REPLACE_WITH_LONG_RANDOM_TURN_PASSWORD"  # do not reuse proxy_password
```

Edit later with `ansible-vault edit ansible/host_vars/<host>.yml`. Keep
credentials out of plaintext inventory and commits. Local TURN `.env` and
`credentials` files are ignored by git. Run the normal playbook from the
repository root:

```sh
ansible-playbook -i ansible/inventory.ini ansible/playbook.yml --ask-vault-pass
```

Requirements when `turn_enabled: true`:

- `turn_public_ip`, `turn_user`, and `turn_password` are required; the playbook
  validates them (including `lib.sh` format/placeholder rules) before making
  changes.
- `proxy_domain` must already be a valid DNS name (validated for Caddy) and is
  used as the TURN realm. Point its A record at `turn_public_ip` so clients can
  use `DOMAIN`; TURN does not read or add certificates/ACME.
- `turn_user` must be 3-64 chars from `A-Za-z0-9._-` and not a placeholder.
  `turn_password` must be 16-128 chars from `A-Za-z0-9._+=?@%-`, must not start
  with `0x`/`0X`, and must not look like a placeholder. Do not reuse the proxy
  password.
- On the host, the playbook creates `/opt/turn` (root, mode `0700`), copies only
  `lib.sh`, `entrypoint.sh`, and `docker-compose.yml`, renders `/opt/turn/.env`
  (root, mode `0600`) from `proxy_domain`/`turn_public_ip`, and renders
  `/opt/turn/credentials` as `65534:65534` mode `0400` with `no_log` and
  `diff: false`. Changed assets, env, or credentials use
  `docker compose up -d --remove-orphans --force-recreate` in `/opt/turn`.

### Manual local Docker usage

Without Ansible, from this `turn/` directory:

```sh
(umask 077; cp .env.example .env)
# edit DOMAIN and TURN_PUBLIC_IP; keep .env owner-only (mode 600)
(umask 077; cp credentials.example credentials)
# edit TURN_USER and TURN_PASSWORD; this is separate from the proxy login
chmod 400 credentials
sudo chown 65534:65534 credentials
docker compose up -d
```

`credentials` contains the TURN username/password and is ignored by git and
Docker builds. The `turn` service runs as nonroot `65534:65534`, read-only,
with `NET_BIND_SERVICE` and a private tmpfs config (mode `0600`, on tmpfs). The
generated coturn config uses `no-tcp`, `no-tcp-relay`, `no-tls`, explicitly
disables DTLS and CLI (`dtls=0`, `cli=0`), and restricts relay ports to
`49160-49179`. Credentials are not passed in argv and are not logged by our
scripts; coturn itself can include the username in authentication-failure log
lines, but not the password.

## Start, verify, and usage

With Ansible: set `turn_enabled: true` and the TURN variables in Vault, then
rerun the playbook. Inspect status on the host:

```sh
cd /opt/turn
docker compose ps
docker compose logs -f turn
```

For manual local use, run `docker compose ps` / `docker compose logs -f turn`
from `turn/`. The endpoint is `turn:DOMAIN:3478?transport=udp` (no
`turns:`/TLS fallback). A wrong password must not produce a relay candidate.
If you use diagnostic tools, do not pass `TURN_PASSWORD` on the command line;
command-line arguments are visible in process listings.

Use the Firefox check below to verify WebRTC selects a local TURN relay
candidate and audio flows both directions. There is no TLS check to run because
TURN is UDP-only and uses no certificates.

### Firefox verification (dedicated profile)

Use a dedicated, disposable Firefox profile for testing; do not put TURN
credentials into your everyday profile or commit a filled `user.js`. `HOST`
must be the DNS hostname for `proxy_domain`, never a raw IPv4 address.

Create/open the profile through `about:profiles` (for example a `turn-test`
profile), note its root directory, and close that Firefox window before editing
`user.js` in the profile root, replacing placeholders only locally:

```js
// Replace HOST, TURN_USER, TURN_PASSWORD only in the local profile.
user_pref("media.peerconnection.default_iceservers", "[{\"urls\":[\"turn:HOST:3478?transport=udp\"],\"username\":\"TURN_USER\",\"credential\":\"TURN_PASSWORD\"}]");
user_pref("media.peerconnection.use_document_iceservers", false);
user_pref("media.peerconnection.ice.relay_only", true);
```

Reopen the profile, confirm the prefs in `about:config`, and make a call (for
example Discord) to a second participant not using this relay. Do not use two
tabs in the same profile as a self-peer test: peers on `turn_public_ip` are
denied, and both sides would share this relay. In `about:webrtc`, confirm the
selected local candidate is the TURN relay candidate for
`turn:HOST:3478?transport=udp` and that audio is audible in both directions. A
wrong password must not produce a relay candidate.

The profile preferences contain the TURN password in clear text. Anything with
access to the profile directory can read them; keep the profile local and
disposable. These preferences only cover WebRTC ICE/TURN in Firefox; TURN is
not an HTTPS proxy. Apps with their own TURN configuration may ignore browser
ICE prefs; there is no guaranteed Discord compatibility. Anyone holding
`TURN_USER`/`TURN_PASSWORD` can use the relay; use a long random TURN-only
password and rotate it to revoke old credentials.

FoxyProxy for the Caddy HTTPS proxy is independent of TURN: configure it only
with the base proxy hostname/port `443` and proxy credentials from the Caddy
`.env`, not with TURN credentials.

## Network and firewall

Allow inbound, from the internet:

- UDP `3478` (TURN)
- UDP `49160-49179` (relay range, published 1:1)

Keep TCP `80` and `443` for Caddy. Allow outbound UDP from the VPS to peer ports
on the internet: TURN relays client traffic to arbitrary peer UDP ports, so an
outbound firewall that only permits DNS/HTTP will break relaying. Do not
publish or allow TCP `3478`, TCP/UDP `5349`, `5766`, `9641`, or other
TURN/admin ports. The generated config disables TCP, TLS, DTLS, and CLI, and
restricts relay ports to `49160-49179`.

When TURN is enabled, the playbook adds `3478/udp` and `49160:49179/udp` in
addition to Caddy's `80/tcp` and `443/tcp` through its UFW block. It ensures
`ufw` is installed via `ansible.builtin.apt` on Debian/Ubuntu when missing,
reads status with `LC_ALL=C`, and fails closed on unknown/error status. By
design the UFW block opens SSH from any source address: `ufw prepend allow
22/tcp` is applied whenever UFW is active or inactive, and on inactive UFW
the live SSH port from `SSH_CONNECTION` is also prepended from any source
(unique ports, so `22` is not duplicated). If UFW is already active it
prepends the all-source `22/tcp` allow rule and adds the Caddy/TURN allow
rules, without enabling UFW, detecting the live SSH port, or changing existing
rules/policies. If UFW is inactive it reads the live SSH server port from the
fourth field of `SSH_CONNECTION` (`become: false`), requires a numeric
`1..65535` port, fails before changing anything if unknown, prepends
all-source allow rules for the unique ports `[22, live SSH port]`
(`ufw prepend allow <port>/tcp`) so they are evaluated before pre-existing
deny rules, seeds the Caddy/TURN rules, then runs `ufw --force enable`. Both
`22/tcp` and the detected live SSH port are opened from all source addresses
(not only the current client IP); use the cloud firewall/security group or
other SSH hardening to restrict sources. Existing rules, other ports, and
default policies are preserved; the playbook never runs `ufw reset`, and check
mode performs only read-only status/SSH checks while allow/enable/install
tasks are skipped (when `ufw` is absent in check mode, status-dependent tasks
are skipped too). Also open those ports (and your SSH ports) in the cloud
security group/firewall. Docker publishes ports through its own iptables
rules, which can bypass UFW `INPUT` rules; use the cloud firewall/security
group as the source of truth, or a `DOCKER-USER` chain rule if host filtering
is required, and verify from outside the host.

## Rotation

Rotate TURN credentials by updating `turn_user`/`turn_password` in Vault and
rerunning the playbook. Rendered asset/env/credential changes recreate the TURN
container via `docker compose up -d --remove-orphans --force-recreate` in
`/opt/turn`. For manual local use, edit `turn/credentials` (keep mode `400`
owned by `65534:65534`) and run
`docker compose up -d --force-recreate turn` in `turn/`.

## Migration from earlier TLS TURN versions (before updating)

The earlier Caddy TURN profile (`turn` + `turn-cert-sync` with TLS `5349/tcp`
and UDP `49160-49260`) and the standalone ACME/certbot mode
(`caddy-turn-standalone` with `acme`, `turn-cert-sync`, `turn`) are removed.
Before updating to this version:

1. Stop and remove the old TURN containers so fresh containers can bind the new
   ports. Overlapping relay ports matter: old relay `49160-49260/udp` overlaps
   the new `49160-49179/udp`, and old `5349/tcp` is no longer used. From the
   old Caddy project root (if the old profile was used):
   `docker compose --profile turn rm -sf turn turn-cert-sync`. If the old
   standalone mode ran on this host, from its `turn/standalone` directory:
   `docker compose down` (do not pass `-v` if you want to keep volumes for
   inspection). Its `acme` container also used TCP `80`, which conflicts with
   Caddy. Do not rely on the new project's `--remove-orphans`: old containers
   have fixed names (`turn`, `turn-cert-sync`, `acme`) outside the new
   `caddy-proxy-turn` project.
2. Preserve Caddy volumes and project. Do not run `docker compose down -v` on
   the Caddy stack. Caddy is deployed at `/opt/caddy-proxy` with the default
   project name `caddy-proxy`, preserving `caddy_data`/`caddy_config` from an
   existing default-project deployment. Record the old `.env` proxy values in
   Vault first, because the playbook renders `/opt/caddy-proxy/.env` from Vault.
3. Update firewall rules before enabling TURN: remove old `5349/tcp` and
   `49160:49260/udp` rules manually from UFW and the cloud firewall/security
   group, then allow UDP `3478` and UDP `49160-49179`. The playbook only adds
   allow rules (to an active UFW after prepending an all-source `22/tcp` SSH
   rule, or to an inactive UFW after prepending all-source allows for the
   unique ports `[22, live SSH port]` from `SSH_CONNECTION` and before
   `ufw --force enable`); it never resets or deletes rules, so cloud rules
   and stale-rule cleanup are manual. A stale wide relay rule
   (`49160:49260/udp`) should not remain once the old setup is retired.
4. After old containers are gone, remove stale `/opt/turn/cert-sync.sh` if
   present and remove unused old certificate volumes (the old `turn_certs`
   volume and standalone ACME volume) only when you no longer need them. Caddy
   volumes stay untouched.
5. Configure TURN in Vault and rerun the playbook. A manual root `.env`
   `TURN_PUBLIC_IP` entry is obsolete; TURN uses `/opt/turn/.env` (or
   `turn/.env` for manual local use) and `turn/credentials`.

## Disabling and rollback

Setting `turn_enabled: false` (or removing it) and rerunning skips TURN
management; it performs no automatic teardown and leaves Caddy untouched. To
retire TURN manually on the host:

```sh
cd /opt/turn
docker compose down
```

(or `docker compose down` in `turn/` for manual local use). The playbook never
resets, deletes rules, or disables UFW, so close UDP `3478` and UDP
`49160-49179` manually in UFW/cloud firewall
(`ufw delete allow 3478/udp` and `ufw delete allow 49160:49179/udp`), and remove
`/opt/turn/credentials` and `/opt/turn/.env` if no longer needed. Caddy and its
`caddy_data`/`caddy_config` volumes/project are unchanged. If the playbook
enabled UFW when it was inactive, it leaves UFW enabled with the SSH and
Caddy/TURN allow rules; disable UFW manually only if you want to return to the
prior state. The playbook-managed all-source SSH allow rules (`22/tcp` and,
when UFW was inactive, the live SSH port) are also left in place and must be
removed manually if no longer wanted. Old TLS firewall rules and old
certificate volumes must be removed separately if migrating.

## Local checks

The repository scripts can be checked without starting the production stack:

```sh
for f in turn/lib.sh turn/entrypoint.sh; do
  sh -n "$f" || exit 1
done
docker compose config >/dev/null
DOMAIN=relay-prod.net TURN_PUBLIC_IP=203.0.113.10 docker compose -f turn/docker-compose.yml config >/dev/null
ansible-playbook --syntax-check -i ansible/inventory.example.ini ansible/playbook.yml
```

The turn service is intentionally isolated to UDP `3478`, UDP relay
`49160-49179`, a read-only filesystem, a private tmpfs config, and no named
certificate volume.
