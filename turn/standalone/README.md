# Standalone TURN VPS (certbot HTTP-01)

This is the second, independent mode: a separate Linux VPS running only
`acme` (certbot standalone), `turn-cert-sync`, and `turn` (coturn). It does not
run Caddy or the proxy and does not read the base `.env` or proxy credentials.
The existing Caddy + TURN profile mode stays unchanged.

## Prerequisites

- DNS: an `A` record for `DOMAIN` (IPv4 only) pointing at this VPS. DNS only;
  no CDN/orange cloud. Before starting, `dig +short A DOMAIN` should match
  `TURN_PUBLIC_IP` and `dig +short AAAA DOMAIN` must be empty (remove any stale
  AAAA record; this mode is IPv4-only).
- Firewall/cloud security group, inbound:
  - TCP `80` for certbot HTTP-01 (keep reachable for renewals)
  - TCP `5349` for TURN over TLS
  - UDP `49160-49260` for the TURN relay range (published 1:1)
- Outbound: TCP `443` for Let's Encrypt (and normal ACME), plus outbound UDP
  from the VPS to peer ports on the internet; TURN relays to arbitrary peer UDP
  ports.
- Do not publish or allow `3478/tcp`, `3478/udp`, `5349/udp`, `5766`, `9641`,
  or other TURN/admin ports.
- Docker with the Compose plugin. Docker-published ports can bypass `ufw`
  `INPUT` rules; use the cloud firewall as the source of truth and test from
  outside the VPS. If host filtering is required, use a `DOCKER-USER` chain
  rule rather than relying on `ufw deny`.

## Setup

Run all commands from `turn/standalone`:

```sh
cd turn/standalone
(umask 077; cp .env.example .env)
# Edit only DOMAIN, EMAIL, TURN_PUBLIC_IP; keep .env owner-only (mode 600).
# Use the real email (you@example.com and similar placeholders are rejected).
(umask 077; cp ../credentials.example credentials)
# Edit TURN_USER and TURN_PASSWORD; this is separate from any proxy login.
chmod 400 credentials
sudo chown 65534:65534 credentials
docker compose up -d
docker compose ps
docker compose logs -f acme
```

`TURN_USER` must be 3-64 characters from `A-Za-z0-9._-` and not a placeholder.
`TURN_PASSWORD` must be 16-128 characters from `A-Za-z0-9._+=?@%-` (no spaces,
quotes, `:`, `#`, or `/`), must not start with `0x`/`0X`, and must not look like
a placeholder. Generate a valid long random password with `openssl rand -hex 24`
(48 hex characters) and paste it into `credentials`; do not reuse the proxy
password.

Starting `docker compose up -d` runs certbot with `--non-interactive
--agree-tos`, which accepts Let's Encrypt's Subscriber Agreement on your
behalf. Review the Let's Encrypt policies at
<https://letsencrypt.org/repository/> and your configuration before starting.

`credentials` contains the TURN username/password and is ignored by git and
Docker builds, along with its backups. The `turn` service runs as nonroot
`65534:65534`; the cert helper is a read-only, networkless root container with
only `CHOWN`; certbot is read-only with only `NET_BIND_SERVICE`. Only certbot
writes the `acme_etc` volume (`/etc/letsencrypt`); the helper mounts that whole
volume read-only for symlinks; the relay never mounts it. `turn_certs` is
separate and relay-visible read-only.

Certbot uses standalone HTTP-01, `--cert-name DOMAIN`,
`--keep-until-expiring`, and a noninteractive loop. It bounds certbot log
rotation to 3 backups on the 16 MiB tmpfs, checks every 12 hours after success,
and backs off 1 hour after a failure; it does not force renewal. The helper
copies `live/$DOMAIN/fullchain.pem` and `live/$DOMAIN/privkey.pem` into
restricted certificate revisions and atomically publishes them. The turn
entrypoint validates that the new key matches the certificate, that the
certificate is not expired, and that its hostname matches `DOMAIN`, then
restarts coturn on verified changes. If inputs are missing, malformed,
placeholder, or the public IP is invalid, the relevant container fails before
asking ACME or starting coturn. `docker compose logs -f turn` shows coturn and
reload activity.

## Troubleshooting issuance

`docker compose logs -f acme` shows only safe status lines; certbot output is
not echoed. Inspect certbot's private logs locally inside the container:

```sh
docker compose exec acme tail -n 100 /tmp/letsencrypt-logs/letsencrypt.log
```

Logs are on the container's ephemeral tmpfs and limited to 3 rotated backups.
Do not paste raw logs; they can contain account/email details. If issuance
fails, check that DNS `A` matches `TURN_PUBLIC_IP` with no stale `AAAA`, TCP
`80` is reachable from the internet (including the cloud firewall and
Docker/UFW caveat above), nothing else owns host port `80`, and `DOMAIN`,
`EMAIL`, and `TURN_PUBLIC_IP` are valid non-placeholders.

## Validate

Use the DNS hostname, never the raw IP, for TLS hostname verification:

```sh
openssl s_client -connect DOMAIN:5349 -servername DOMAIN \
  -verify_hostname DOMAIN -verify_return_error </dev/null
```

For the relay itself, use the Firefox verification steps in
[turn/README.md](../README.md#firefox-verification-dedicated-profile), but use
this standalone VPS hostname for `turns:HOST:5349?transport=tcp`. Make a
Discord call to a second participant not using this same relay; two tabs in the
same profile are not a valid self-peer test (peers on `TURN_PUBLIC_IP` are
denied). In `about:webrtc`, confirm the selected local candidate is the TURN
relay candidate and audio is audible in both directions.

FoxyProxy and WebRTC/TURN are separate: configure FoxyProxy in the dedicated
profile only for the original Caddy proxy host (proxy credentials from the
original stack), while the TURN `HOST` above is this standalone VPS's
`DOMAIN`. Do not point either at the other host. There is no guaranteed
Discord compatibility, and TURN over TLS is not an HTTPS proxy.

## Renewal and rotation

- Certificate renewal is automatic through the certbot loop (logs private in
  container tmpfs, max 3 backups) and the helper's 30-second checks; no Caddy
  restart exists in this mode. Failures retry after 1 hour.
- Rotate TURN credentials by editing `credentials` (keep mode `400`, owner
  `65534:65534`), then recreate only the turn service:
  `docker compose up -d --force-recreate turn`.
- Check current logs with `docker compose logs -f acme` or
  `docker compose logs -f turn`.

## Safe rollback

Stop only TURN while keeping ACME renewal/account state:

```sh
docker compose stop turn turn-cert-sync
```

Or remove the standalone stack without deleting named volumes:

```sh
docker compose down
```

Do **not** pass `-v` to `docker compose down` if you want to preserve the
Let's Encrypt account/certificate volume (`caddy-turn-standalone_acme_etc`).
Close TCP `80`, TCP `5349`, and UDP `49160-49260` in the cloud firewall if
retiring the VPS.
Remove `credentials` if it is no longer needed when fully retiring the mode.
The original Caddy stack and its volumes are untouched.

## Local checks

```sh
for f in ../lib.sh ../cert-sync.sh ../entrypoint.sh ./acme.sh; do
  sh -n "$f" || exit 1
done
docker compose config >/dev/null
```

This file intentionally contains no proxy settings and no parent `.env`
dependency; running from `turn/standalone` uses only its own `.env`.
