# Optional TURN profile

This is an opt-in coturn service for a single public IPv4 Linux VPS. It serves
TURN over TCP/TLS on port `5349` and relays only UDP ports `49160-49260`. It
does not use Caddy's `forward_proxy` credentials or expose them to coturn.

The base `docker compose up -d` still starts only Caddy. Nothing here runs until
the `turn` profile is enabled and its credentials file is created.

For a separate Linux VPS without Caddy, using certbot HTTP-01 and its own
Compose project, see [standalone/README.md](standalone/README.md). The two
modes are independent and do not share `.env` or proxy credentials.

## Prerequisites

- The base Caddy stack is running and has issued a certificate for `DOMAIN` in
  the `caddy_data` volume. The A record for `DOMAIN` must point at the VPS
  public IPv4 address.
- A public (globally routable) IPv4 address in `.env`:

  ```sh
  TURN_PUBLIC_IP=203.0.113.10   # replace with the VPS public IPv4
  ```

  Missing, private, loopback, link-local, multicast, documentation-range and
  malformed addresses are rejected before coturn starts.
- A separate TURN credential file at `turn/credentials` (gitignored and
  excluded from Docker builds). Do not reuse the proxy login:

  ```sh
  (umask 077; cp turn/credentials.example turn/credentials)
  # edit TURN_USER and TURN_PASSWORD (long random password, no spaces/quotes)
  chmod 400 turn/credentials
  sudo chown 65534:65534 turn/credentials
  ```

  `umask 077` keeps the file owner-only while you edit it; do not leave it
  world-readable. The coturn container runs as uid/gid `65534:65534` (nonroot)
  and reads this file read-only. The helper that copies certificates also needs
  to read Caddy's root-owned data, so it runs as root on a read-only filesystem
  with only `CHOWN`; published certificate directories stay root-owned with the
  turn GID (`65534`) and group read/traverse permissions.

  Generate a random password, for example:

  ```sh
  openssl rand -base64 32 | tr -d '/+='
  ```

  Keep `turn/credentials` private and out of git; credentials backups
  (`turn/credentials*`) are ignored by git and excluded from Docker builds.
  Missing, placeholder, malformed, duplicated, group/world-readable, or
  `0x`-prefixed passwords make the turn container exit before rendering its
  config or starting coturn.

## Start and verify

After Caddy is healthy and `turn/credentials` is in place:

```sh
docker compose --profile turn up -d turn-cert-sync turn
docker compose --profile turn ps
docker compose --profile turn logs -f turn
```

The certificate helper waits for
`/data/caddy/certificates/<issuer>/$DOMAIN/$DOMAIN.crt` and `.key`, verifies a
complete pair exists, copies only that pair into the private `turn_certs`
volume with restricted permissions, and atomically publishes it. Caddy renews
its certificate normally. The helper checks for changes every 30 seconds; when
the pair changes, the turn entrypoint verifies the new key matches the
certificate, that the certificate is not expired, and that its hostname matches
the current `DOMAIN` (`openssl x509 -checkhost`), then cleanly restarts
`turnserver`. The volume retains only the active revision and the previous one;
older tracked revisions and stale partial publications are removed without
touching the active pair. If `DOMAIN` changes, the old hostname's certificate is
rejected and turn waits for the new domain's pair.

Check TLS from a machine using the DNS hostname `DOMAIN` (not a raw IP address)
so hostname verification is meaningful:

```sh
# TLS listener on 5349 (plain TURN is not used; cert must match DOMAIN)
openssl s_client -connect DOMAIN:5349 -servername DOMAIN \
  -verify_hostname DOMAIN -verify_return_error </dev/null
```

Use the dedicated Firefox profile check below to verify that WebRTC selects a
local TURN relay candidate and that audio flows both directions. A wrong
password must not produce a relay candidate. If you use diagnostic tools, do not
pass `TURN_PASSWORD` on the command line; command-line arguments are visible in
process listings.

### Firewall and Docker caveat

Allow inbound, from the internet:

- TCP `5349` (TURN over TLS)
- UDP `49160-49260` (relay range, published 1:1)

Keep ports `80/tcp` and `443/tcp` for Caddy. Allow outbound UDP from the VPS to
peer ports on the internet: TURN relays client traffic to arbitrary peer UDP
ports, so an outbound firewall that only permits DNS/HTTP will break relaying.
Do not publish or allow `3478/tcp`, `3478/udp`, `5349/udp`, `5766`, `9641`, or
any other TURN/admin port. The generated coturn config disables plain UDP and
TCP listeners and CLI, and does not start DTLS.

Docker-published ports are forwarded by Docker's iptables rules; `ufw` rules on
the host may not block or allow them the way an `INPUT` rule would. Prefer the
cloud provider's firewall/security group as the source of truth, and test from
outside the VPS. If host-level filtering is required, use a `DOCKER-USER`
iptables chain rule (or disable Docker's direct publishing for the turn
profile) rather than relying on `ufw deny`.

## Credentials, renewal, and rollback

- Credentials live only in the bind-mounted `turn/credentials` file and the
  generated configuration on the turn container's private tmpfs (mode `0600`).
  They are not passed in argv, not in the base `.env`, and not logged by our
  scripts. coturn itself can include the username in authentication-failure
  log lines; it does not log the password.
- Rotate credentials by editing `turn/credentials`, keeping mode `400` owned by
  `65534:65534`, then recreating only the turn service:
  `docker compose --profile turn up -d --force-recreate turn`.
- Certificate renewal is automatic through Caddy and `turn-cert-sync`; no
  restart of Caddy is needed.
- Roll back TURN alone without touching Caddy:

  ```sh
  docker compose --profile turn stop turn turn-cert-sync
  docker compose --profile turn rm -f turn turn-cert-sync
  ```

  Then close TCP `5349` and UDP `49160-49260` in the cloud firewall. Remove
  the generated `turn_certs` volume only after the containers are gone, and
  remove `turn/credentials` if you no longer need TURN. Caddy and its volumes
  are unchanged. Certificate volume retention is bounded to active plus
  previous; do not run broad cleanup commands inside `turn_certs`.

## Firefox verification (dedicated profile)

Use a dedicated, disposable Firefox profile for testing; do not put TURN
credentials into your everyday profile or commit a filled `user.js`. `HOST`
must be the DNS hostname for `DOMAIN`, never a raw IPv4 address, so TLS
hostname verification is meaningful. The three preferences below are the
minimal set this repository expects from Firefox's documented ICE defaults;
they have not been tested end-to-end against every Firefox version.

Create and open the profile through `about:profiles` (for example, create a
`turn-test` profile and launch it in a new browser), and note its root
directory shown there. Close that Firefox window before editing `user.js` in
the profile root, replacing the placeholders only locally:

```js
// Replace HOST, TURN_USER, TURN_PASSWORD only in the local profile.
user_pref("media.peerconnection.default_iceservers", "[{\"urls\":[\"turns:HOST:5349?transport=tcp\"],\"username\":\"TURN_USER\",\"credential\":\"TURN_PASSWORD\"}]");
user_pref("media.peerconnection.use_document_iceservers", false);
user_pref("media.peerconnection.ice.relay_only", true);
```

Reopen that profile from `about:profiles`, confirm the prefs in `about:config`,
and install/configure FoxyProxy only in this dedicated profile if you also use
it with the Caddy HTTPS proxy (`DOMAIN:443`, with the base proxy credentials
from `.env`). Then make a Discord call to a second participant who is not using
this same TURN relay. Do not use two tabs in the same profile as a self-peer
test: peers on `TURN_PUBLIC_IP` are denied, and both sides would share this
relay. In `about:webrtc`, confirm the selected local candidate is the TURN relay
candidate for `turns:HOST:5349?transport=tcp` and that audio is audible in both
directions. A wrong password must not produce a relay candidate.

The profile preferences contain the TURN password in clear text. Any page or
extension running in that profile can trigger WebRTC using those credentials,
and anything with access to the profile directory can read them; keep the
profile local and disposable.

These preferences only cover WebRTC ICE/TURN in Firefox; they are not an HTTP
proxy setup. In particular:

- TURN over TLS is not HTTPS; it only carries TURN allocations for WebRTC.
- Apps with their own TURN configuration (including many chat/VoIP sites such
  as Discord) may ignore browser ICE prefs or require different transports.
  There is no guaranteed Discord compatibility.
- Anyone holding `TURN_USER`/`TURN_PASSWORD` can use the relay; the credentials
  are exposed to the local profile and any client configured with them. Use a
  long random TURN-only password and revoke by rotating it.
- coturn's TLS endpoint (`5349`) accepts TLS, not plain TURN; a plain TCP/STUN
  connection to `5349` is reset. Plain TCP/UDP `3478` is not published. Verify
  this yourself on the target host with the checks above rather than assuming
  firewall behavior.

## Local checks

The repository scripts can be checked without starting the production stack:

```sh
for f in turn/lib.sh turn/cert-sync.sh turn/entrypoint.sh; do
  sh -n "$f" || exit 1
done
docker compose config >/dev/null
docker compose --profile turn config >/dev/null
```

The turn service is intentionally isolated to TCP `5349`, UDP relay
`49160-49260`, a read-only filesystem, a private tmpfs config, and a dedicated
`turn_certs` volume.
