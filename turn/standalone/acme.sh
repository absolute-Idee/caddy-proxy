#!/bin/sh
# POSIX ACME loop for the standalone mode: validates inputs, then runs
# certbot standalone HTTP-01 in a retry loop. Certbot output is not echoed.
set -eu
umask 077
. /opt/turn/lib.sh

validate_email() {
  _email=${1:-}
  [ -n "$_email" ] || fail "EMAIL is required"
  case "$_email" in
    ?*@?*.?*) ;;
    *) fail "EMAIL is malformed" ;;
  esac
  case "$_email" in
    *[!A-Za-z0-9._%+@-]*|*@*@*|.*|*..*|*.@*|*@.*|*.) fail "EMAIL is malformed" ;;
  esac
  _email_lc=$(printf '%s' "$_email" | tr 'A-Z' 'a-z')
  case "$_email_lc" in
    *@example.com|*@example.org|*@example.net|*@*.example.com|*@*.example.org|*@*.example.net|*@localhost|*@*.localhost|*@*.test|*@*.invalid|*change-me*|*placeholder*|*you@*)
      fail "EMAIL looks like a placeholder" ;;
  esac
}

DOMAIN=${DOMAIN:-}
EMAIL=${EMAIL:-}
TURN_PUBLIC_IP=${TURN_PUBLIC_IP:-}
validate_domain "$DOMAIN"
validate_email "$EMAIL"
validate_public_ipv4 "$TURN_PUBLIC_IP"

CERTBOT_CONFIG=/etc/letsencrypt
WORK_DIR=/tmp/letsencrypt-work
LOGS_DIR=/tmp/letsencrypt-logs
OUT_FILE=/tmp/certbot-output

mkdir -p "$CERTBOT_CONFIG" "$WORK_DIR" "$LOGS_DIR"

child=
stop() {
  if [ -n "${child:-}" ]; then
    kill -TERM "$child" 2>/dev/null || true
    wait "$child" 2>/dev/null || true
  fi
  exit 0
}
trap stop TERM INT

request_certificate() {
  rm -f "$OUT_FILE"
  certbot certonly --standalone --preferred-challenges http --http-01-port 80 \
    --cert-name "$DOMAIN" --keep-until-expiring --non-interactive \
    --agree-tos --no-eff-email --email "$EMAIL" --domain "$DOMAIN" \
    --config-dir "$CERTBOT_CONFIG" --work-dir "$WORK_DIR" --logs-dir "$LOGS_DIR" \
    --max-log-backups 3 --quiet > "$OUT_FILE" 2>&1 &
  child=$!
  if wait "$child"; then
    _rc=0
  else
    _rc=$?
  fi
  child=
  rm -f "$OUT_FILE"
  return "$_rc"
}

while :; do
  echo "acme: checking certificate for $DOMAIN"
  _rc=0
  request_certificate || _rc=$?
  if [ "$_rc" -eq 0 ]; then
    _delay=43200
    echo "acme: certificate check succeeded for $DOMAIN; next check in 12h"
  else
    _delay=3600
    echo "acme: certificate request failed for $DOMAIN (exit $_rc); retrying in 1h" >&2
    echo "acme: inspect private logs locally (do not share raw logs): docker compose exec acme tail -n 100 /tmp/letsencrypt-logs/letsencrypt.log" >&2
  fi
  sleep "$_delay" &
  child=$!
  wait "$child" 2>/dev/null || true
  child=
done
