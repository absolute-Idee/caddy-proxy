#!/bin/sh
# Shared validation helpers for the optional Telegram WEB proxy (POSIX sh).

fail() {
  printf 'tproxy: %s\n' "$*" >&2
  exit 1
}

validate_base_path() {
  _bp=${1:-}
  [ -n "$_bp" ] || fail "base path is required"
  [ "${#_bp}" -le 128 ] || fail "base path is too long"
  case "$_bp" in
    /*|*/|*//*) fail "base path must be slash-separated segments without leading, trailing or empty segments" ;;
  esac
  _bp_old_ifs=$IFS
  IFS=/
  set -- $_bp
  IFS=$_bp_old_ifs
  for _bp_seg in "$@"; do
    [ -n "$_bp_seg" ] || fail "base path has an empty segment"
    case "$_bp_seg" in
      [A-Za-z0-9]*) ;;
      *) fail "base path segments must start with a letter or digit" ;;
    esac
    case "$_bp_seg" in
      *[!A-Za-z0-9_-]*) fail "base path segments must match [A-Za-z0-9][A-Za-z0-9_-]*" ;;
    esac
  done
}

validate_public_ipv4() {
  _ip=${1:-}
  [ -n "$_ip" ] || fail "public IPv4 address is required"
  case "$_ip" in *[!0-9.]*|*..*|.*|*.) fail "public IPv4 address is not a valid IPv4 address" ;; esac
  _ip_old_ifs=$IFS
  IFS=.
  set -- $_ip
  IFS=$_ip_old_ifs
  [ "$#" -eq 4 ] || fail "public IPv4 address must be an IPv4 address"
  for _ip_oct in "$@"; do
    case "$_ip_oct" in ''|*[!0-9]*|0?*) fail "public IPv4 address is not a valid IPv4 address" ;; esac
    [ "${#_ip_oct}" -le 3 ] || fail "public IPv4 address is not a valid IPv4 address"
    [ "$_ip_oct" -le 255 ] || fail "public IPv4 address is not a valid IPv4 address"
  done
  _ip_old_ifs=$IFS
  IFS=.
  set -- $_ip
  IFS=$_ip_old_ifs
  _ip_a=$1 _ip_b=$2 _ip_c=$3 _ip_d=$4
  if [ "$_ip_a" -eq 0 ] || [ "$_ip_a" -eq 10 ] || [ "$_ip_a" -eq 127 ] || [ "$_ip_a" -ge 224 ]; then
    fail "public IPv4 address must be a public unicast IPv4 address"
  fi
  if [ "$_ip_a" -eq 100 ] && [ "$_ip_b" -ge 64 ] && [ "$_ip_b" -le 127 ]; then
    fail "public IPv4 address must be a public unicast IPv4 address"
  fi
  if [ "$_ip_a" -eq 169 ] && [ "$_ip_b" -eq 254 ]; then
    fail "public IPv4 address must be a public unicast IPv4 address"
  fi
  if [ "$_ip_a" -eq 172 ] && [ "$_ip_b" -ge 16 ] && [ "$_ip_b" -le 31 ]; then
    fail "public IPv4 address must be a public unicast IPv4 address"
  fi
  if [ "$_ip_a" -eq 192 ] && [ "$_ip_b" -eq 168 ]; then
    fail "public IPv4 address must be a public unicast IPv4 address"
  fi
  if [ "$_ip_a" -eq 192 ] && [ "$_ip_b" -eq 0 ] && { [ "$_ip_c" -eq 0 ] || [ "$_ip_c" -eq 2 ]; }; then
    fail "public IPv4 address must be a public unicast IPv4 address"
  fi
  if [ "$_ip_a" -eq 192 ] && [ "$_ip_b" -eq 88 ] && [ "$_ip_c" -eq 99 ]; then
    fail "public IPv4 address must be a public unicast IPv4 address"
  fi
  if [ "$_ip_a" -eq 198 ] && { [ "$_ip_b" -eq 18 ] || [ "$_ip_b" -eq 19 ]; }; then
    fail "public IPv4 address must be a public unicast IPv4 address"
  fi
  if [ "$_ip_a" -eq 198 ] && [ "$_ip_b" -eq 51 ] && [ "$_ip_c" -eq 100 ]; then
    fail "public IPv4 address must be a public unicast IPv4 address"
  fi
  if [ "$_ip_a" -eq 203 ] && [ "$_ip_b" -eq 0 ] && [ "$_ip_c" -eq 113 ]; then
    fail "public IPv4 address must be a public unicast IPv4 address"
  fi
}

validate_mtproxy_secret() {
  _sec=${1:-}
  [ -n "$_sec" ] || fail "MTProxy secret is required"
  [ "${#_sec}" -eq 32 ] || fail "MTProxy secret must be 32 lowercase hex characters"
  case "$_sec" in
    *[!0-9a-f]*) fail "MTProxy secret must be 32 lowercase hex characters" ;;
  esac
  case "$_sec" in
    00000000000000000000000000000000|ffffffffffffffffffffffffffffffff|0123456789abcdef0123456789abcdef)
      fail "MTProxy secret must not be a placeholder" ;;
  esac
}
