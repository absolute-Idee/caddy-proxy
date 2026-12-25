#!/bin/sh
# Copy only the exact DOMAIN certificate pair from Caddy's data volume into
# a restricted shared volume. Runs as root (read-only rootfs) only to read
# Caddy's files and set the turn GID on published files.
set -eu
. /opt/turn/lib.sh

DOMAIN=${DOMAIN:-}
validate_domain "$DOMAIN"

INTERVAL=${TURN_SYNC_INTERVAL:-30}
CERT_SOURCE=${TURN_CERT_SOURCE:-caddy}
case "$CERT_SOURCE" in
  caddy|letsencrypt) ;;
  *) fail "unsupported TURN_CERT_SOURCE" ;;
esac
CERT_ROOT=/data/caddy/certificates
OUT=/certs
TURN_GID=65534
MANIFEST="$OUT/revisions"

drop_revision() {
  _rev=$1
  is_revision_name "$_rev" || return 0
  rm -f "$OUT/$_rev/turn.crt" "$OUT/$_rev/turn.key" 2>/dev/null || true
  rmdir "$OUT/$_rev" 2>/dev/null || true
}

prune_revisions() {
  [ -f "$MANIFEST" ] || return 0
  _active=$(readlink "$OUT/current" 2>/dev/null || true)
  [ -n "$_active" ] || return 0
  _previous=$(readlink "$OUT/previous" 2>/dev/null || true)
  while IFS= read -r _rev || [ -n "$_rev" ]; do
    is_revision_name "$_rev" || continue
    if [ "$_rev" = "$_active" ] || [ "$_rev" = "$_previous" ]; then
      continue
    fi
    [ -d "$OUT/$_rev" ] || continue
    drop_revision "$_rev"
  done < "$MANIFEST"
}

record_revision() {
  _tmp="$OUT/.revisions.$$"
  if [ -f "$MANIFEST" ]; then
    cp "$MANIFEST" "$_tmp"
  else
    : > "$_tmp"
  fi
  printf '%s\n' "$1" >> "$_tmp"
  mv -fT "$_tmp" "$MANIFEST"
}

set_link() {
  _target=$1
  _link=$2
  _tmp="$OUT/.link.$$"
  rm -f "$_tmp"
  ln -s "$_target" "$_tmp"
  mv -fT "$_tmp" "$_link"
}

if [ "$CERT_SOURCE" = "caddy" ] && [ ! -d "$CERT_ROOT" ]; then
  echo "turn-cert-sync: waiting for $CERT_ROOT"
fi
[ -d "$OUT" ] || fail "$OUT volume is missing"

while :; do
  prune_revisions

  pair_crt=
  pair_key=
  if [ "$CERT_SOURCE" = "letsencrypt" ]; then
    live_crt="/data/live/$DOMAIN/fullchain.pem"
    live_key="/data/live/$DOMAIN/privkey.pem"
    if [ -f "$live_crt" ] && [ -f "$live_key" ] && [ -s "$live_crt" ] && [ -s "$live_key" ]; then
      pair_crt=$live_crt
      pair_key=$live_key
    fi
  else
    best_mtime=-1
    for crt in "$CERT_ROOT"/*/"$DOMAIN/$DOMAIN.crt"; do
      [ -f "$crt" ] || continue
      key=${crt%.crt}.key
      [ -f "$key" ] || continue
      [ -s "$crt" ] && [ -s "$key" ] || continue
      mtime=$(stat -c '%Y' "$crt" 2>/dev/null || echo 0)
      if [ "$mtime" -gt "$best_mtime" ]; then
        pair_crt=$crt
        pair_key=$key
        best_mtime=$mtime
      fi
    done
  fi

  active=$(readlink "$OUT/current" 2>/dev/null || true)
  if [ -z "$pair_crt" ]; then
    echo "turn-cert-sync: waiting for certificate for $DOMAIN"
  elif [ -n "$active" ] && [ -f "$OUT/$active/turn.crt" ] && [ -f "$OUT/$active/turn.key" ] \
    && cmp -s "$pair_crt" "$OUT/$active/turn.crt" && cmp -s "$pair_key" "$OUT/$active/turn.key"; then
    :
  else
    rev="rev.$(date +%s).$$"
    if ! mkdir "$OUT/$rev" 2>/dev/null; then
      echo "turn-cert-sync: revision name collision, retrying" >&2
      sleep "$INTERVAL"
      continue
    fi
    record_revision "$rev"
    if cp "$pair_crt" "$OUT/$rev/turn.crt" \
      && cp "$pair_key" "$OUT/$rev/turn.key" \
      && chmod 440 "$OUT/$rev/turn.crt" "$OUT/$rev/turn.key" \
      && chmod 750 "$OUT/$rev" \
      && chown "0:$TURN_GID" "$OUT/$rev/turn.crt" "$OUT/$rev/turn.key" \
      && chown "0:$TURN_GID" "$OUT/$rev" \
      && sync; then
      previous_ok=1
      if is_revision_name "$active"; then
        if set_link "$active" "$OUT/previous"; then
          :
        else
          previous_ok=0
        fi
      fi
      if [ "$previous_ok" -eq 1 ] && set_link "$rev" "$OUT/current"; then
        echo "turn-cert-sync: published $rev"
        prune_revisions
      else
        echo "turn-cert-sync: failed to activate certificate revision" >&2
        drop_revision "$rev"
      fi
    else
      echo "turn-cert-sync: failed to publish certificate pair" >&2
      drop_revision "$rev"
    fi
  fi
  sleep "$INTERVAL"
done
