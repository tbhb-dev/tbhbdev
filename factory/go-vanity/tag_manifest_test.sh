#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

generator="$TEST_SRCDIR/$TAG_MANIFEST_RLOCATIONPATH"
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
export GIT_AUTHOR_NAME=Rehearsal GIT_AUTHOR_EMAIL=rehearsal@example.com
export GIT_COMMITTER_NAME=Rehearsal GIT_COMMITTER_EMAIL=rehearsal@example.com

origin="$TEST_TMPDIR/origin"
git init -q --bare --initial-branch=main "$origin"
git clone -q "$origin" "$TEST_TMPDIR/work"
cd "$TEST_TMPDIR/work"

for mod in config support x; do
  mkdir -p "factory/$mod/pkg"
  printf 'module go.tbhb.dev/tbhbdev/factory/%s\n' "$mod" >"factory/$mod/go.mod"
  : >"factory/$mod/go.sum"
  printf 'package pkg\n' >"factory/$mod/pkg/source.go"
done
git add factory && git commit -qm 'Initial modules'
c1=$(git rev-parse HEAD)
git tag -a 'factory/config/v0.1.9' -m 'config v0.1.9' "$c1"
git tag -a 'factory/support/v0.1.0' -m 'support v0.1.0' "$c1"

printf 'const V = 10\n' >>factory/config/pkg/source.go
git commit -qam 'Config v0.1.10'
c2=$(git rev-parse HEAD)
git tag -a 'factory/config/v0.1.10' -m 'config v0.1.10' "$c2"
git push -q origin main --tags

# Divergent branch with a higher tag that must be ignored on main.
git checkout -qb side "$c1"
printf 'const Side = 1\n' >>factory/config/pkg/source.go
git commit -qam 'Divergent config'
c_side=$(git rev-parse HEAD)
git tag -a 'factory/config/v0.1.11' -m 'config v0.1.11' "$c_side"
git push -q origin side "refs/tags/factory/config/v0.1.11:refs/tags/factory/config/v0.1.11"
git checkout -q main

bash "$generator" --out "$TEST_TMPDIR/m1.txt"
m1=$(<"$TEST_TMPDIR/m1.txt")
[[ $m1 == "$(printf 'go.tbhb.dev/tbhbdev/factory/config v0.1.10 %s clean\ngo.tbhb.dev/tbhbdev/factory/support v0.1.0 %s clean\ngo.tbhb.dev/tbhbdev/factory/x none - dirty' "$c2" "$c1")" ]]

# Late tag on the same commit changes the manifest output.
git tag -a 'factory/config/v0.1.12' -m 'late tag' "$c2"
git push -q origin "refs/tags/factory/config/v0.1.12:refs/tags/factory/config/v0.1.12"
bash "$generator" --out "$TEST_TMPDIR/m2.txt"
m2=$(<"$TEST_TMPDIR/m2.txt")
[[ $m2 == "$(printf 'go.tbhb.dev/tbhbdev/factory/config v0.1.12 %s clean\ngo.tbhb.dev/tbhbdev/factory/support v0.1.0 %s clean\ngo.tbhb.dev/tbhbdev/factory/x none - dirty' "$c2" "$c1")" ]]

# Untagged release source change marks the module dirty.
printf 'const Untagged = 1\n' >>factory/config/pkg/source.go
git commit -qam 'Untagged release source change' && git push -q origin main
bash "$generator" --out "$TEST_TMPDIR/m3.txt"
m3=$(<"$TEST_TMPDIR/m3.txt")
[[ $m3 == "$(printf 'go.tbhb.dev/tbhbdev/factory/config v0.1.12 %s dirty\ngo.tbhb.dev/tbhbdev/factory/support v0.1.0 %s clean\ngo.tbhb.dev/tbhbdev/factory/x none - dirty' "$c2" "$c1")" ]]
