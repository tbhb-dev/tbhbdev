#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Starts the receiver and tunnel from an image that names its digest
# (`<name>@sha256:<64 hex digits>` or `sha256:<64 hex digits>`; a tag is
# refused). Nothing but `--pull never` may follow the image.
#
# Before Compose runs it checks that:
# - secrets/webhook_secret and secrets/tunnel_token are regular files, not
#   symlinks, with mode 400 and owner uid 65532;
# - secrets/github_app_key is a regular file, not a symlink, with mode 400 or
#   600;
# - RECEIVER_RESOLV_CONF, from the environment or `.env` beside compose.yaml
#   (a relative path starts there), is a non-empty regular file.
# A helper container, HELPER_IMAGE (a digest reference to an image with sh, cp,
# mkdir, chmod, chown and mv), then copies the key into secrets/runtime/, a root
# 700 directory, as 65532:65532 mode 400, and renames it into place. The helper
# has no network and the script never prints the key.
#
# DEPLOY_DOCKER_SUDO=1 runs docker through sudo for an account with only
# `sudo docker` access. Put METRICS_NETWORK in `.env` beside compose.yaml.
#
# Usage: HELPER_IMAGE=<digest ref> [RECEIVER_RESOLV_CONF=<file>] [DEPLOY_DOCKER_SUDO=1] deploy/up.sh <image> [--pull never]
set -eu

LC_ALL=C
export LC_ALL

die() {
  echo "up.sh: $1" >&2
  exit 2
}

digest_ref='^([a-z0-9]+((\.|_|__|-+)[a-z0-9]+)*(/[a-z0-9]+((\.|_|__|-+)[a-z0-9]+)*)*@)?sha256:[0-9a-f]{64}$'

image=${1:-}
case $image in
*[[:space:]]*) die "the image must not contain whitespace or a newline" ;;
esac
printf '%s\n' "$image" | grep -Eq "$digest_ref" ||
  die "the image must be <name>@sha256:<64 hex digits> or sha256:<64 hex digits>, got '$image'"
shift

case $# in
0) ;;
2) if [ "$1" != --pull ] || [ "$2" != never ]; then die "the only argument allowed after the image is '--pull never'"; fi ;;
*) die "the only argument allowed after the image is '--pull never'" ;;
esac

helper=${HELPER_IMAGE:-}
case $helper in
*[[:space:]]*) die "HELPER_IMAGE must not contain whitespace" ;;
esac
printf '%s\n' "$helper" | grep -Eq "$digest_ref" || die "HELPER_IMAGE must be a digest reference"

deploy_dir=$(CDPATH='' cd "$(dirname "$0")" && pwd)
secrets=$deploy_dir/secrets

for name in webhook_secret tunnel_token; do
  if [ -L "$secrets/$name" ] || [ ! -f "$secrets/$name" ] ||
    [ -z "$(find "$secrets/$name" -type f -perm 0400 -user 65532 2>/dev/null || true)" ]; then
    die "secrets/$name must be a regular file, not a symlink, with mode 400 and owner uid 65532"
  fi
done

key=$secrets/github_app_key
if [ -L "$key" ] || [ ! -f "$key" ] ||
  [ -z "$(find "$key" -type f \( -perm 0400 -o -perm 0600 \) 2>/dev/null || true)" ]; then
  die "secrets/github_app_key must be a regular file, not a symlink, with mode 400 or 600"
fi

resolv=${RECEIVER_RESOLV_CONF:-}
if [ -z "$resolv" ] && [ -f "$deploy_dir/.env" ]; then
  resolv=$(sed -n 's/^RECEIVER_RESOLV_CONF=//p' "$deploy_dir/.env" | tail -n 1 || true)
fi
[ -n "$resolv" ] || die "RECEIVER_RESOLV_CONF is required"
case $resolv in
/*) ;;
*) resolv=$deploy_dir/$resolv ;;
esac
if [ -L "$resolv" ] || [ ! -f "$resolv" ] || [ ! -s "$resolv" ]; then
  die "RECEIVER_RESOLV_CONF must name a non-empty regular file"
fi

docker_cmd=docker
if [ "${DEPLOY_DOCKER_SUDO:-0}" = 1 ]; then
  docker_cmd="sudo docker"
fi

# shellcheck disable=SC2086 # docker_cmd is "docker" or "sudo docker"
$docker_cmd run --rm --network none --log-driver none \
  -v "$secrets:/secrets" "$helper" sh -c '
    set -eu
    mkdir -p /secrets/runtime
    chown 0:0 /secrets/runtime
    chmod 700 /secrets/runtime
    cp /secrets/github_app_key /secrets/runtime/.github_app_key.new
    chmod 400 /secrets/runtime/.github_app_key.new
    chown 65532:65532 /secrets/runtime/.github_app_key.new
    mv /secrets/runtime/.github_app_key.new /secrets/runtime/github_app_key
  '

env_file=$(mktemp)
trap 'rm -f "$env_file"' EXIT
printf 'GITHUB_METRICS_IMAGE=%s\nRECEIVER_RESOLV_CONF=%s\n' "$image" "$resolv" >"$env_file"

set -- -f "$deploy_dir/compose.yaml" --env-file "$env_file" up -d --force-recreate "$@"
if [ -f "$deploy_dir/.env" ]; then
  set -- --env-file "$deploy_dir/.env" "$@"
fi

# shellcheck disable=SC2086
$docker_cmd compose "$@"
