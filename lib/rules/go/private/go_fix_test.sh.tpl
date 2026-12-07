#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Runs `go fix -diff ./...` over a scratch copy of a module, offline.
# Generated from go_fix_test.sh.tpl by go_fix_test; the @@NAME@@ markers
# are filled in at analysis time.

set -euo pipefail

root=$(pwd -P)
go="$root/@@GO@@"
manifest=@@MANIFEST@@
proxy_rel=@@PROXY@@

work="$TEST_TMPDIR/work"
mod="$work/mod"
mkdir -p "$mod" "$work/home" "$work/tmp"
# Real copies: the go command reads the module tree and Bazel's runfiles are
# symlinks.
while IFS=$'\t' read -r _role src dest; do
  mkdir -p "$mod/$(dirname "$dest")"
  cp "$src" "$mod/$dest"
done <"$manifest"

goroot=$(dirname "$(dirname "$go")")
export GOROOT=$goroot
export PATH="$goroot/bin:$PATH"
export HOME="$work/home"
export TMPDIR="$work/tmp"
export GOCACHE="$work/gocache"
export GOPATH="$work/gopath"
export GOMODCACHE="$work/gopath/pkg/mod"
if [[ -n $proxy_rel ]]; then
  proxy="$root/$proxy_rel"
  # The go command wants a file URL with a drive letter on Windows
  # (file:///C:/...), where `cygpath -m` gives C:/...
  if command -v cygpath >/dev/null; then
    proxy=$(cygpath -m "$proxy")
    export GOPROXY="file:///$proxy"
  else
    export GOPROXY="file://$proxy"
  fi
else
  export GOPROXY=off
fi
export GOSUMDB=off
# -modcacherw: Bazel deletes TEST_TMPDIR, module cache included.
export GOFLAGS="-modcacherw"
export GOTOOLCHAIN=local
export GOWORK=off
export GOENV=off
export GOTELEMETRY=off
export CGO_ENABLED=0

cd "$mod"
status=0
"$go" fix -diff ./... || status=$?
if ((status != 0)); then
  echo "go_fix_test: FAIL: go fix -diff exited $status: Go code needs modernization (diff above) or failed to load" >&2
  exit 1
fi
echo "go_fix_test: ok: no fixes needed"
