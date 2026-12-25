#!/bin/sh
# Shared validation helpers for the optional TURN profile (POSIX sh).

fail() {
  printf 'turn: %s\n' "$*" >&2
  exit 1
}

is_revision_name() {
  case "${1:-}" in
    rev.[0-9]*.[0-9]*) ;;
    *) return 1 ;;
  esac
  _rev_rest=${1#rev.}
  case "$_rev_rest" in
    *.*.*|*[!0-9.]*|.*|*.) return 1 ;;
  esac
  return 0
}

validate_domain() {
  _d=${1:-}
  [ -n "$_d" ] || fail "DOMAIN is required"
  [ "${#_d}" -le 253 ] || fail "DOMAIN is too long"
  case "$_d" in
    .*|*.|*..*|*[!a-z0-9.-]*|*-.*|*.-*|*-) fail "DOMAIN is malformed (use a lowercase DNS name)" ;;
    example.com|example.org|example.net|*.example.com|*.example.org|*.example.net|localhost|*.localhost)
      fail "DOMAIN is a placeholder" ;;
  esac
  _has_alpha=0
  _old_ifs=$IFS
  IFS=.
  set -- $_d
  IFS=$_old_ifs
  [ "$#" -ge 2 ] || fail "DOMAIN must contain a dot"
  for _label in "$@"; do
    [ -n "$_label" ] && [ "${#_label}" -le 63 ] || fail "DOMAIN label is invalid"
    case "$_label" in
      [a-z0-9]*) ;;
      *) fail "DOMAIN label must start with a letter or digit" ;;
    esac
    case "$_label" in
      *[a-z0-9]) ;;
      *) fail "DOMAIN label must end with a letter or digit" ;;
    esac
    case "$_label" in *[a-z]*) _has_alpha=1 ;; esac
  done
  [ "$_has_alpha" -eq 1 ] || fail "DOMAIN must not be an IP address"
}

validate_public_ipv4() {
  _ip=${1:-}
  [ -n "$_ip" ] || fail "TURN_PUBLIC_IP is required"
  case "$_ip" in *[!0-9.]*|*..*|.*|*.) fail "TURN_PUBLIC_IP is not a valid IPv4 address" ;; esac
  _old_ifs=$IFS
  IFS=.
  set -- $_ip
  IFS=$_old_ifs
  [ "$#" -eq 4 ] || fail "TURN_PUBLIC_IP must be an IPv4 address"
  for _oct in "$@"; do
    case "$_oct" in ''|*[!0-9]*|0?*) fail "TURN_PUBLIC_IP is not a valid IPv4 address" ;; esac
    [ "${#_oct}" -le 3 ] || fail "TURN_PUBLIC_IP is not a valid IPv4 address"
    [ "$_oct" -le 255 ] || fail "TURN_PUBLIC_IP is not a valid IPv4 address"
  done
  _old_ifs=$IFS
  IFS=.
  set -- $_ip
  IFS=$_old_ifs
  _a=$1 _b=$2 _c=$3 _d=$4
  if [ "$_a" -eq 0 ] || [ "$_a" -eq 10 ] || [ "$_a" -eq 127 ] || [ "$_a" -ge 224 ]; then
    fail "TURN_PUBLIC_IP must be a public unicast IPv4 address"
  fi
  if [ "$_a" -eq 100 ] && [ "$_b" -ge 64 ] && [ "$_b" -le 127 ]; then
    fail "TURN_PUBLIC_IP must be a public unicast IPv4 address"
  fi
  if [ "$_a" -eq 169 ] && [ "$_b" -eq 254 ]; then
    fail "TURN_PUBLIC_IP must be a public unicast IPv4 address"
  fi
  if [ "$_a" -eq 172 ] && [ "$_b" -ge 16 ] && [ "$_b" -le 31 ]; then
    fail "TURN_PUBLIC_IP must be a public unicast IPv4 address"
  fi
  if [ "$_a" -eq 192 ] && [ "$_b" -eq 168 ]; then
    fail "TURN_PUBLIC_IP must be a public unicast IPv4 address"
  fi
  if [ "$_a" -eq 192 ] && [ "$_b" -eq 0 ] && { [ "$_c" -eq 0 ] || [ "$_c" -eq 2 ]; }; then
    fail "TURN_PUBLIC_IP must be a public unicast IPv4 address"
  fi
  if [ "$_a" -eq 192 ] && [ "$_b" -eq 88 ] && [ "$_c" -eq 99 ]; then
    fail "TURN_PUBLIC_IP must be a public unicast IPv4 address"
  fi
  if [ "$_a" -eq 198 ] && { [ "$_b" -eq 18 ] || [ "$_b" -eq 19 ]; }; then
    fail "TURN_PUBLIC_IP must be a public unicast IPv4 address"
  fi
  if [ "$_a" -eq 198 ] && [ "$_b" -eq 51 ] && [ "$_c" -eq 100 ]; then
    fail "TURN_PUBLIC_IP must be a public unicast IPv4 address"
  fi
  if [ "$_a" -eq 203 ] && [ "$_b" -eq 0 ] && [ "$_c" -eq 113 ]; then
    fail "TURN_PUBLIC_IP must be a public unicast IPv4 address"
  fi
}

load_credentials() {
  _file=${1:-}
  [ -n "$_file" ] || fail "credentials file path is required"
  [ -f "$_file" ] || fail "TURN credentials file is missing: $_file"
  [ -r "$_file" ] || fail "TURN credentials file is not readable"
  [ ! -L "$_file" ] || fail "TURN credentials file must not be a symlink"
  _mode=$(stat -c '%a' "$_file" 2>/dev/null || true)
  case "$_mode" in
    400|0400|600|0600) ;;
    *) fail "TURN credentials file must have mode 400 or 600" ;;
  esac
  TURN_AUTH_USER=
  TURN_AUTH_PASS=
  _seen_user=0
  _seen_pass=0
  while IFS= read -r _line || [ -n "$_line" ]; do
    case "$_line" in
      ''|'#'*) continue ;;
    esac
    case "$_line" in
      *=*) ;;
      *) fail "TURN credentials file has a malformed line" ;;
    esac
    _key=${_line%%=*}
    _val=${_line#*=}
    case "$_key" in
      TURN_USER)
        [ "$_seen_user" -eq 0 ] || fail "TURN_USER is duplicated"
        _seen_user=1
        TURN_AUTH_USER=$_val
        ;;
      TURN_PASSWORD)
        [ "$_seen_pass" -eq 0 ] || fail "TURN_PASSWORD is duplicated"
        _seen_pass=1
        TURN_AUTH_PASS=$_val
        ;;
      *) fail "TURN credentials file has an unknown key" ;;
    esac
  done < "$_file"
  [ -n "$TURN_AUTH_USER" ] || fail "TURN_USER is missing"
  [ -n "$TURN_AUTH_PASS" ] || fail "TURN_PASSWORD is missing"

  case "$TURN_AUTH_USER" in
    ''|*[!A-Za-z0-9._-]*) fail "TURN_USER is malformed" ;;
  esac
  [ "${#TURN_AUTH_USER}" -ge 3 ] && [ "${#TURN_AUTH_USER}" -le 64 ] || fail "TURN_USER length must be 3-64"
  _user_lc=$(printf '%s' "$TURN_AUTH_USER" | tr 'A-Z' 'a-z')
  case "$_user_lc" in
    change-me|changeme|example|example-user|user|test|admin|turn|turnuser|placeholder|your-user|replace-me)
      fail "TURN_USER is a placeholder" ;;
  esac

  case "$TURN_AUTH_PASS" in
    0x*|0X*) fail "TURN_PASSWORD must not start with 0x" ;;
  esac
  case "$TURN_AUTH_PASS" in
    ''|*[!A-Za-z0-9._+=?@%-]*) fail "TURN_PASSWORD is malformed" ;;
  esac
  [ "${#TURN_AUTH_PASS}" -ge 16 ] && [ "${#TURN_AUTH_PASS}" -le 128 ] || fail "TURN_PASSWORD length must be 16-128"
  _pass_lc=$(printf '%s' "$TURN_AUTH_PASS" | tr 'A-Z' 'a-z')
  case "$_pass_lc" in
    *change-me*|*changeme*|*placeholder*|*example*|*password*|*passw0rd*|*secret*|*replace-me*|*replace_me*|*your-password*)
      fail "TURN_PASSWORD looks like a placeholder" ;;
  esac
}
