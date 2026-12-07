#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

bumper="$TEST_SRCDIR/$BUMP_PINS_RLOCATIONPATH"
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
export GIT_AUTHOR_NAME=Rehearsal GIT_AUTHOR_EMAIL=rehearsal@example.com
export GIT_COMMITTER_NAME=Rehearsal GIT_COMMITTER_EMAIL=rehearsal@example.com

work="$TEST_TMPDIR/work"
origin="$TEST_TMPDIR/origin"
bin="$TEST_TMPDIR/bin"
state="$TEST_TMPDIR/gh_state"
mkdir -p "$bin" "$state"

# Stub go and gh so the test runs offline without network or GitHub API access.
cat >"$bin/go" <<'GOSTUB'
#!/usr/bin/env bash
set -euo pipefail
case "${1:-}" in
get)
  req=$2
  mod=${req%@*}
  ver=${req#*@}
  awk -v mod="$mod" -v ver="$ver" '{ if ($1 == mod) $2 = ver; else if ($1 == "require" && $2 == mod) $3 = ver; print }' go.mod >go.mod.tmp
  mv go.mod.tmp go.mod
  printf '%s %s h1:zip=\n%s %s/go.mod h1:mod=\n' "$mod" "$ver" "$mod" "$ver" >go.sum
  ;;
mod)
  ;;
*)
  exit 1
  ;;
esac
GOSTUB
chmod +x "$bin/go"

export GH_STATE_DIR="$state"
cat >"$bin/gh" <<'GHSTUB'
#!/usr/bin/env bash
set -euo pipefail
case "${1:-} ${2:-}" in
"pr list")
  branch=""
  while (($# > 0)); do
    case $1 in
    --head) branch=$2; shift 2 ;;
    *) shift ;;
    esac
  done
  if [[ -f "$GH_STATE_DIR/pr_${branch//\//_}" ]]; then
    cat "$GH_STATE_DIR/pr_${branch//\//_}"
  fi
  ;;
"pr create")
  branch=""
  while (($# > 0)); do
    case $1 in
    --head) branch=$2; shift 2 ;;
    *) shift ;;
    esac
  done
  count=$(find "$GH_STATE_DIR" -maxdepth 1 -name 'pr_*' | wc -l | tr -d ' ')
  num=$((count + 1))
  printf '%s\n' "$num" >"$GH_STATE_DIR/pr_${branch//\//_}"
  printf 'https://example.invalid/pull/%s\n' "$num"
  ;;
*)
  exit 1
  ;;
esac
GHSTUB
chmod +x "$bin/gh"
export PATH="$bin:$PATH"

git init -q --bare --initial-branch=main "$origin"
git clone -q "$origin" "$work"
cd "$work"

mkdir -p factory/cli
cat >factory/cli/go.mod <<'EOF'
module go.tbhb.dev/tbhbdev/factory/cli

require go.tbhb.dev/tbhbdev/factory/config v0.1.0
EOF
printf 'go.tbhb.dev/tbhbdev/factory/config v0.1.0 h1:old=\n' >factory/cli/go.sum
git add factory
git commit -qm 'Add consumer with v0.1.0 pin'
git push -q origin main

cat >"$TEST_TMPDIR/manifest.txt" <<'EOF'
go.tbhb.dev/tbhbdev/factory/config v0.1.1 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa clean
EOF

# First event opens one PR and bumps go.mod and go.sum.
bash "$bumper" --manifest "$TEST_TMPDIR/manifest.txt" --consumers factory/cli
pr_count=$(find "$state" -maxdepth 1 -name 'pr_*' | wc -l | tr -d ' ')
[[ $pr_count == 1 ]]
git --git-dir="$origin" show "chore/bump-sibling-pins-factory-cli:factory/cli/go.mod" | grep -qF 'v0.1.1'
git --git-dir="$origin" show "chore/bump-sibling-pins-factory-cli:factory/cli/go.sum" | grep -qF 'v0.1.1/go.mod h1:mod='

# Duplicate event refreshes without opening a second PR.
bash "$bumper" --manifest "$TEST_TMPDIR/manifest.txt" --consumers factory/cli
pr_count=$(find "$state" -maxdepth 1 -name 'pr_*' | wc -l | tr -d ' ')
[[ $pr_count == 1 ]]

# Already current consumer is a no-op.
cat >"$TEST_TMPDIR/manifest.txt" <<'EOF'
go.tbhb.dev/tbhbdev/factory/config v0.1.0 aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa clean
EOF
bash "$bumper" --manifest "$TEST_TMPDIR/manifest.txt" --consumers factory/cli
pr_count=$(find "$state" -maxdepth 1 -name 'pr_*' | wc -l | tr -d ' ')
[[ $pr_count == 1 ]]
