#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Checks that every release asset has a checksum file that matches it.
set -euo pipefail

checked=0
for path in "$@"; do
  if [[ $path == *.sha256 ]]; then
    continue
  fi
  if [[ ! -f $path.sha256 ]]; then
    echo "no checksum file for $path" >&2
    exit 1
  fi
  (cd "$(dirname "$path")" && sha256sum --check --strict "$(basename "$path").sha256")
  checked=$((checked + 1))
done
if [[ $checked -ne 4 ]]; then
  echo "expected 4 assets, checked $checked" >&2
  exit 1
fi
