#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail
attributes=${TEST_SRCDIR:?}/${ATTRIBUTES_RLOCATIONPATH:?}
git_tool=${TEST_SRCDIR}/${GIT_RLOCATIONPATH:?}
export PATH="${git_tool%/*}:$PATH"
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1 GIT_TEMPLATE_DIR=''
scratch=$(mktemp -d "${TEST_TMPDIR:-${TMPDIR:-/tmp}}/gitattributes-merge.XXXXXX")
trap 'rm -rf "$scratch"' EXIT
cd "$scratch"

git init -q -b main
identity=(-c user.name=test -c user.email=test@example.invalid)
cp "$attributes" .gitattributes
printf 'alpha\nbeta\n' >.cspell-words.txt
git add -A
git "${identity[@]}" commit -qm base

# V1: the root attributes mark the append-only list for the union merge.
rule=$(git check-attr merge -- .cspell-words.txt)
[[ $rule == '.cspell-words.txt: merge: union' ]] || exit 1

# V2: two branches that each append a word merge without a conflict.
for word in gamma delta; do
  git checkout -q -b "$word" main
  printf '%s\n' "$word" >>.cspell-words.txt
  git "${identity[@]}" commit -qam "add $word"
done
git checkout -q gamma
git "${identity[@]}" merge -q --no-edit delta
for word in alpha beta gamma delta; do
  grep -qx "$word" .cspell-words.txt || exit 1
done
