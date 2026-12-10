#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

copies="$(dirname "$1")"
shift
for source in "$@"; do
  cmp -- "$source" "$copies/${source##*/}"
done
