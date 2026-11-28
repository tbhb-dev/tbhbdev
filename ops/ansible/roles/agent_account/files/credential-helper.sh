#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -eu
cat >/dev/null
dir=$(dirname -- "$0")
token=$(cat -- "$dir/token")
[ -n "$token" ]
printf '{"headers":{"Authorization":["Bearer %s"]}}\n' "$token"
