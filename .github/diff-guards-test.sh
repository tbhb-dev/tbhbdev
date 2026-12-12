#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Checks the diff guards against fixture diffs: each refused case fails, and a
# clean diff passes.

set -euo pipefail

guard="$PWD/.github/diff-guards.sh"
work="$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/guards.XXXXXX")"
trap 'rm -rf "$work"' EXIT
cd "$work"
git init -q .
git config user.name test
git config user.email test@example.com
mkdir pkg
printf '"""A package."""\n' >pkg/__init__.py
printf 'tbhb_test(\n    name = "reach_budget",\n    reach = {\n        "pkg.mod": 40,\n    },\n)\n\ntbhb_test(\n    name = "other",\n    shards = 3,\n)\n' >BUILD.bazel
git add .
git commit -q -m base
base="$(git rev-parse HEAD)"
: >none.md
printf 'Design reason: the module now serves both callers.\n' >reason.md

# Commits the change made by the given command and runs the guard on it.
# Usage: guard BODY_FILE COMMAND...
guard() {
  local body=$1
  shift
  git reset -q --hard "$base"
  "$@"
  git commit -q -a -m change
  bash "$guard" "$base" HEAD "$body" 2>/dev/null
}
fails() {
  if guard "$@"; then
    echo "Passed a refused diff: $*" >&2
    exit 1
  fi
}

import_in_init() { printf 'from pkg import mod\n' >>pkg/__init__.py; }
docstring_edit() { printf '"""A package for the modules."""\n' >pkg/__init__.py; }
new_init() { mkdir pkg2 && printf 'x = 1\n' >pkg2/__init__.py && git add pkg2; }
raise_ceiling() { sed -i 's/"pkg.mod": 40/"pkg.mod": 41/' BUILD.bazel; }
lower_ceiling() { sed -i 's/"pkg.mod": 40/"pkg.mod": 39/' BUILD.bazel; }
raise_other() { sed -i 's/shards = 3/shards = 4/' BUILD.bazel; }
touch_readme() { echo hi >README.md && git add README.md; }

# AC1: a statement added to a package __init__.py fails, in an old file or a new one.
fails none.md import_in_init
fails none.md new_init
# V1: a docstring edit passes.
guard none.md docstring_edit

# AC2: a raised ceiling fails without a design reason, and passes with one.
fails none.md raise_ceiling
guard reason.md raise_ceiling
# A lowered ceiling and a number outside any ceiling pass.
guard none.md lower_ceiling
guard none.md raise_other
# V1: a diff that changes nothing guarded passes.
guard none.md touch_readme
