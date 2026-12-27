#!/bin/sh
# Validate inputs, keep official MTProxy routing data fresh, and supervise the
# pinned MTProxy binary inside the shared Caddy network namespace.
set -eu
. /usr/local/lib/tproxy/lib.sh

ROUTE_DIR=${MTPROXY_ROUTE_DIR:-/var/lib/mtproxy}
SECRET_FILE=${MTPROXY_SECRET_FILE:-/run/secrets/mtproxy_secret}
PUBLIC_IP=${TPROXY_PUBLIC_IP:-}
WORKERS=${MTPROXY_WORKERS:-1}
MAX_CONNECTIONS=${MTPROXY_MAX_CONNECTIONS:-4096}
REFRESH_INTERVAL=${MTPROXY_REFRESH_INTERVAL:-86400}

case "$WORKERS" in ''|*[!0-9]*|0*) fail "MTPROXY_WORKERS must be a positive integer" ;; esac
[ "${#WORKERS}" -le 3 ] && [ "$WORKERS" -le 256 ] || fail "MTPROXY_WORKERS must be between 1 and 256"
case "$MAX_CONNECTIONS" in ''|*[!0-9]*|0*) fail "MTPROXY_MAX_CONNECTIONS must be a positive integer" ;; esac
case "$REFRESH_INTERVAL" in ''|*[!0-9]*|0*) fail "MTPROXY_REFRESH_INTERVAL must be a positive integer" ;; esac
validate_public_ipv4 "$PUBLIC_IP"

[ -d "$ROUTE_DIR" ] && [ -w "$ROUTE_DIR" ] || fail "$ROUTE_DIR is missing or not writable"
[ -f "$SECRET_FILE" ] && [ ! -L "$SECRET_FILE" ] || fail "MTProxy secret file is missing: $SECRET_FILE"
[ -r "$SECRET_FILE" ] || fail "MTProxy secret file is not readable: $SECRET_FILE"
_secret_mode=$(stat -c '%a' "$SECRET_FILE" 2>/dev/null || true)
case "$_secret_mode" in
  400|0400|600|0600) ;;
  *) fail "MTProxy secret file must have mode 400 or 600" ;;
esac
MT_PROXY_SECRET=$(tr -d '\r\n' < "$SECRET_FILE")
unset _secret_mode
case "$MT_PROXY_SECRET" in
  dd*) if [ "${#MT_PROXY_SECRET}" -eq 34 ]; then MT_PROXY_SECRET=${MT_PROXY_SECRET#dd}; fi ;;
esac
validate_mtproxy_secret "$MT_PROXY_SECRET"

config_valid() {
  _f=$1
  [ -f "$_f" ] && [ ! -L "$_f" ] || return 1
  [ "$(wc -c < "$_f")" -ge 100 ] || return 1
  grep -q '^default ' "$_f" || return 1
  grep -q '^proxy_for ' "$_f" || return 1
}

secret_valid() {
  _f=$1
  [ -f "$_f" ] && [ ! -L "$_f" ] || return 1
  [ "$(wc -c < "$_f")" -eq 128 ]
}

fetch_proxy_secret() {
  _dest="$ROUTE_DIR/proxy-secret"
  _tmp=$(mktemp "$_dest.XXXXXX") || return 1
  if ! curl --fail --silent --show-error --location --connect-timeout 10 --max-time 60 \
      --proto '=https' --proto-redir '=https' --tlsv1.2 \
      --output "$_tmp" https://core.telegram.org/getProxySecret; then
    rm -f "$_tmp"
    return 1
  fi
  if [ "$(wc -c < "$_tmp")" -ne 128 ]; then
    rm -f "$_tmp"
    return 1
  fi
  chmod 600 "$_tmp"
  mv -f "$_tmp" "$_dest"
  return 0
}

refresh_changed=0
refresh_proxy_config() {
  refresh_changed=0
  _dest="$ROUTE_DIR/proxy-multi.conf"
  _tmp=$(mktemp "$_dest.XXXXXX") || return 1
  if ! curl --fail --silent --show-error --location --connect-timeout 10 --max-time 60 \
      --proto '=https' --proto-redir '=https' --tlsv1.2 \
      --output "$_tmp" https://core.telegram.org/getProxyConfig; then
    rm -f "$_tmp"
    return 1
  fi
  _size=$(wc -c < "$_tmp")
  if [ "$_size" -lt 100 ] || ! grep -q '^default ' "$_tmp" || ! grep -q '^proxy_for ' "$_tmp"; then
    rm -f "$_tmp"
    return 1
  fi
  chmod 600 "$_tmp"
  if [ -f "$_dest" ] && [ ! -L "$_dest" ] && cmp -s "$_tmp" "$_dest"; then
    rm -f "$_tmp"
    return 0
  fi
  mv -f "$_tmp" "$_dest"
  refresh_changed=1
  return 0
}

if ! secret_valid "$ROUTE_DIR/proxy-secret"; then
  fetch_proxy_secret || fail "could not fetch MTProxy proxy-secret"
fi
if ! refresh_proxy_config && ! config_valid "$ROUTE_DIR/proxy-multi.conf"; then
  fail "could not fetch MTProxy proxy-multi.conf"
fi

detect_local_ipv4() {
  _raw=$(ip -4 route get 149.154.175.50 2>/dev/null || true)
  _addr=$(printf '%s\n' "$_raw" | awk '{for (i = 1; i <= NF; i++) if ($i == "src") { print $(i + 1); exit }}')
  if [ -z "$_addr" ]; then
    _addr=$(ip -4 -o addr show scope global 2>/dev/null | awk '{ split($4, a, "/"); print a[1]; exit }')
  fi
  printf '%s\n' "$_addr"
}

child=
shutdown=0
terminate_child() {
  if [ -n "${child:-}" ]; then
    kill -TERM "$child" 2>/dev/null || true
  fi
  shutdown=1
}
trap terminate_child TERM INT

next_refresh=$(( $(date +%s) + REFRESH_INTERVAL ))
while [ "$shutdown" -eq 0 ]; do
  local_ip=$(detect_local_ipv4)
  case "$local_ip" in
    ''|*[!0-9.]*) fail "could not determine the container local IPv4 address" ;;
  esac
  nat_args=
  if [ "$local_ip" != "$PUBLIC_IP" ]; then
    nat_args="--nat-info $local_ip:$PUBLIC_IP"
  fi
  printf 'event=mtproxy_start workers=%s max_connections=%s nat_info=%s\n' \
    "$WORKERS" "$MAX_CONNECTIONS" "${nat_args:+yes}" >&2
  # Stock MTProxy accepts only -S for the secret; it stays out of env/logs.
  # shellcheck disable=SC2086
  /usr/local/bin/mtproto-proxy -u mtproxy -p 8888 -H 2398 -S "$MT_PROXY_SECRET" $nat_args \
    --aes-pwd "$ROUTE_DIR/proxy-secret" "$ROUTE_DIR/proxy-multi.conf" \
    -M "$WORKERS" -C "$MAX_CONNECTIONS" --http-stats &
  child=$!

  refresh_requested=0
  while kill -0 "$child" 2>/dev/null; do
    if [ "$shutdown" -eq 1 ]; then
      wait "$child" 2>/dev/null || true
      exit 0
    fi
    now=$(date +%s)
    if [ "$now" -ge "$next_refresh" ]; then
      if refresh_proxy_config; then
        next_refresh=$((now + REFRESH_INTERVAL))
        if [ "$refresh_changed" -eq 1 ]; then
          printf 'event=mtproxy_config_changed\n' >&2
          refresh_requested=1
          kill -TERM "$child" 2>/dev/null || true
          break
        fi
      else
        printf 'event=mtproxy_config_refresh_failed\n' >&2
        next_refresh=$((now + REFRESH_INTERVAL))
      fi
    fi
    sleep 1
  done

  status=0
  wait "$child" 2>/dev/null || status=$?
  child=
  if [ "$shutdown" -eq 1 ]; then
    exit 0
  fi
  if [ "$refresh_requested" -eq 1 ]; then
    continue
  fi
  printf 'event=mtproxy_exited status=%s\n' "$status" >&2
  sleep 3
done
