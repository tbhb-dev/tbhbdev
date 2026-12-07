#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Vendors a copy of a Go module, offline, and scans the vendor tree with
# gomodscan. Generated from go_mod_scan.sh.tpl by go_mod_scan_test; the
# @@NAME@@ markers are filled in at analysis time.

set -euo pipefail

root=$(pwd -P)
go="$root/@@GO@@"
gomodscan="$root/"@@GOMODSCAN@@
manifest=@@MANIFEST@@
proxy="$root/"@@PROXY@@

work="$TEST_TMPDIR/work"
mod="$work/mod"
mkdir -p "$mod" "$work/home"
# Real copies: the go command reads the module tree and Bazel's runfiles are
# symlinks.
while IFS=$'\t' read -r src dest; do
  mkdir -p "$mod/$(dirname "$dest")"
  cp "$src" "$mod/$dest"
done <"$manifest"

goroot=$(dirname "$(dirname "$go")")
export GOROOT=$goroot
export PATH="$goroot/bin:$PATH"
export HOME="$work/home"
export GOCACHE="$work/gocache"
export GOPATH="$work/gopath"
export GOMODCACHE="$work/gopath/pkg/mod"
# The go command wants a file URL with a drive letter on Windows
# (file:///C:/...), where `cygpath -m` gives C:/...
if command -v cygpath >/dev/null; then
  proxy=$(cygpath -m "$proxy")
  export GOPROXY="file:///$proxy"
else
  export GOPROXY="file://$proxy"
fi
# go.sum is what is checked; the checksum database is not consulted.
export GOSUMDB=off
# -modcacherw: Bazel deletes TEST_TMPDIR, module cache included.
export GOFLAGS="-modcacherw"
export GOTOOLCHAIN=local
export GOWORK=off
export GOTELEMETRY=off

cd "$mod"
"$go" mod vendor
if [[ ! -f "$mod/vendor/modules.txt" ]]; then
  echo "go_mod_scan_test: ok: no dependencies to scan"
  exit 0
fi

# Exit 1 is a finding and 2 an operational failure; the report is on stdout.
status=0
"$gomodscan" -modroot "$mod" || status=$?
if ((status != 0)); then
  echo "go_mod_scan_test: FAIL: gomodscan exited $status" >&2
  exit 1
fi
echo "go_mod_scan_test: ok: no retracted, deprecated or malicious module"
