#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# The release asset is a linux executable, and two separate builds of it have
# the same bytes. The checksum file names the asset and holds its SHA-256.
set -euo pipefail

asset=${TEST_SRCDIR:?}/${ASSET_RLOCATIONPATH:?}
again=$TEST_SRCDIR/${REBUILD_RLOCATIONPATH:?}
checksum=$TEST_SRCDIR/${CHECKSUM_RLOCATIONPATH:?}

# Prints the SHA-256 of a file. The runner has sha256sum, macOS has shasum.
sum() {
  local line
  line=$(sha256sum "$1" 2>/dev/null || shasum -a 256 "$1")
  printf '%s\n' "${line%% *}"
}

first=$(sum "$asset")
second=$(sum "$again")
if [[ $first != "$second" ]]; then
  echo 'FAIL: two builds of the asset must have the same bytes' >&2
  exit 1
fi

magic=$(head -c 4 "$asset" | od -An -c || true)
if [[ ${magic// /} != '177ELF' ]]; then
  echo 'FAIL: the asset must be a Linux ELF executable' >&2
  exit 1
fi

content=$(<"$checksum")
if [[ $content != "$first  tbhbdev-deploy_linux_amd64" ]]; then
  echo 'FAIL: the checksum file must hold "<sha256>  tbhbdev-deploy_linux_amd64"' >&2
  exit 1
fi
