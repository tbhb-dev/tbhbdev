#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# A git credential helper that answers with the read-only tbhb-dev token that sits
# beside it. Git only calls it for tbhb-dev URLs, and it stays silent without a token.
set -eu
cat >/dev/null
[ "${1:-}" = get ] || exit 0
dir=$(dirname -- "$0")
token=$(cat -- "${dir}/tbhb-dev-token" 2>/dev/null || true)
[ -n "$token" ] || exit 0
printf 'username=x-access-token\npassword=%s\n' "$token"
