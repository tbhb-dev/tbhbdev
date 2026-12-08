#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

publisher="$TEST_SRCDIR/$PUBLISH_CLI_RLOCATIONPATH"
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
export GIT_AUTHOR_NAME=Rehearsal GIT_AUTHOR_EMAIL=rehearsal@example.com
export GIT_COMMITTER_NAME=Rehearsal GIT_COMMITTER_EMAIL=rehearsal@example.com

# A stand-in for gh that keeps each release as a directory: a `draft` marker
# and one file per uploaded asset. FAKE_GH_DROP names an asset it loses.
mkdir "$TEST_TMPDIR/bin" "$TEST_TMPDIR/releases"
cat >"$TEST_TMPDIR/bin/gh" <<'GH'
#!/usr/bin/env bash
set -euo pipefail
[[ $1 == release ]] || exit 1
dir="$FAKE_GH_STATE/${3//\//_}"
case $2 in
view)
  [[ -d $dir ]] || { echo 'release not found' >&2; exit 1; }
  if [[ $* == *isDraft* ]]; then
    [[ -e $dir/draft ]] && echo true || echo false
  else
    ls "$dir" | grep -v '^draft$' || true
  fi
  ;;
create) mkdir "$dir" && touch "$dir/draft" ;;
upload)
  for file in "${@:4}"; do
    [[ $file == --* || ${file##*/} == "${FAKE_GH_DROP:-}" ]] || cp "$file" "$dir/"
  done
  ;;
edit) rm "$dir/draft" ;;
esac
GH
chmod +x "$TEST_TMPDIR/bin/gh"
export PATH="$TEST_TMPDIR/bin:$PATH" FAKE_GH_STATE="$TEST_TMPDIR/releases"

origin="$TEST_TMPDIR/origin"
git init -q --bare --initial-branch=main "$origin"
git clone -q "$origin" "$TEST_TMPDIR/work"
cd "$TEST_TMPDIR/work"

assets="$TEST_TMPDIR/assets"
mkdir "$assets"
for name in tbhbdev-next_{linux,darwin}_{amd64,arm64} SHA256SUMS; do
  printf '%s\n' "$name" >"$assets/$name"
done

mkdir -p factory/config factory/cli
printf 'module go.tbhb.dev/tbhbdev/factory/config\n' >factory/config/go.mod
printf 'package config\n' >factory/config/config.go
pin() {
  printf 'module go.tbhb.dev/tbhbdev/factory/cli\n\nrequire go.tbhb.dev/tbhbdev/factory/config %s\n' "$1" >factory/cli/go.mod
}
pin v0.1.0
git add factory
git commit -qm 'Add the modules'
git tag -a factory/config/v0.1.0 -m config
printf 'const V = 1\n' >>factory/config/config.go
git commit -qam 'Advance config'
git tag -a factory/config/v0.1.1 -m config
git push -q origin main --tags
stale=$(git rev-parse HEAD)

publish() { bash "$publisher" "$@" 2>&1; }
refused() {
  local expected=$1 output
  shift
  if output=$(publish "$@"); then
    printf 'Unexpected success: %s\n' "$*" >&2
    exit 1
  fi
  [[ $output == *"$expected"* ]] || {
    printf '%s\n' "$output" >&2; exit 1
  }
}

refused 'stale pin' 0.1.0 "$stale" "$assets" publish

pin v0.1.1
git commit -qam 'Pin the current config'
head=$(git rev-parse HEAD)
git push -q origin main
refused 'not the checked-out commit' 0.1.0 "$stale" "$assets" publish
git commit --allow-empty -qm 'Unreviewed'
unreviewed=$(git rev-parse HEAD)
refused 'not on reviewed main' 0.1.0 "$unreviewed" "$assets" publish
git reset -q --hard "$head"
rm "$assets/tbhbdev-next_darwin_amd64"
refused 'incomplete' 0.1.0 "$head" "$assets" publish
tags=$(git -C "$origin" tag --list 'factory/cli/*')
[[ -z $tags ]]
printf 'tbhbdev-next_darwin_amd64\n' >"$assets/tbhbdev-next_darwin_amd64"
FAKE_GH_DROP=SHA256SUMS refused 'incomplete' 0.1.0 "$head" "$assets" publish
rm -r "$FAKE_GH_STATE/factory_cli_v0.1.0"

# A rehearsal leaves a draft; the release reuses it, and a retry succeeds.
publish 0.1.0 "$head" "$assets" draft
peeled=$(git -C "$origin" rev-parse 'refs/tags/factory/cli/v0.1.0^{commit}')
[[ $peeled == "$head" ]]
[[ -e $FAKE_GH_STATE/factory_cli_v0.1.0/draft ]]
for _ in 1 2; do
  publish 0.1.0 "$head" "$assets" publish
  [[ ! -e $FAKE_GH_STATE/factory_cli_v0.1.0/draft ]]
  files=$(find "$FAKE_GH_STATE/factory_cli_v0.1.0" -type f)
  count=$(wc -l <<<"$files")
  [[ $count == 5 ]]
done

# The tag never moves to another commit.
git commit --allow-empty -qm 'Next'
git push -q origin main
next=$(git rev-parse HEAD)
refused 'tag factory/cli/v0.1.0 is at' 0.1.0 "$next" "$assets" publish
