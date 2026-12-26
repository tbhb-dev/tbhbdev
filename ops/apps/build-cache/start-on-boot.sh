#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Starts the cache at boot, once Tailscale has set CACHE_BIND_ADDR. Docker
# itself can start before that, and then it leaves the container stopped.
set -eu

PATH=$PATH:/usr/local/bin:/usr/sbin:/sbin
cd "$(dirname "$0")"

fail() {
  echo "The build cache didn't start: $1" >&2
  exit 1
}

addr=$(sed -n 's/^CACHE_BIND_ADDR=//p' compose.env)
case "$addr" in
'' | 0.0.0.0 | :: | '*') fail 'set CACHE_BIND_ADDR to one address in compose.env.' ;;
esac

has_addr() {
  addrs=$(ip address show) || return 1
  case "$addrs" in *" $addr/"*) ;; *) return 1 ;; esac
}

attempt=0
until has_addr; do
  attempt=$((attempt + 1))
  [ "$attempt" -lt 60 ] || fail 'no interface has CACHE_BIND_ADDR.'
  sleep "${WAIT_SECONDS:-5}"
done
docker-compose --env-file compose.env up -d
