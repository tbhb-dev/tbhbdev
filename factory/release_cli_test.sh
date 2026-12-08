#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

release="$TEST_SRCDIR/$RELEASE_RLOCATIONPATH"
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
export GIT_AUTHOR_NAME=Rehearsal GIT_AUTHOR_EMAIL=rehearsal@example.com
export GIT_COMMITTER_NAME=Rehearsal GIT_COMMITTER_EMAIL=rehearsal@example.com
export GITHUB_REPOSITORY=example/repo

# A fake gh keeps one directory per release: `draft` and its assets.
mkdir "$TEST_TMPDIR/bin"
cat >"$TEST_TMPDIR/bin/gh" <<'GH'
#!/usr/bin/env bash
state="$GH_STATE/${3//\//_}"
case "$1 $2" in
"api repos"*) echo "${CHECKS:-1}" ;;
"release view")
  [[ -d $state ]] || exit 1
  if [[ $* == *isDraft* ]]; then cat "$state/draft"; else ls "$state/assets"; fi ;;
"release create") mkdir -p "$state/assets" && echo true >"$state/draft" ;;
"release upload")
  for file in "${@:4}"; do
    [[ $file == --clobber || $file == */${DROP:-.} ]] || cp "$file" "$state/assets/"
  done ;;
"release edit") echo false >"$state/draft" ;;
esac
GH
chmod +x "$TEST_TMPDIR/bin/gh"
export PATH="$TEST_TMPDIR/bin:$PATH" GH_STATE="$TEST_TMPDIR/releases"

origin="$TEST_TMPDIR/origin"
git init -q --bare --initial-branch=main "$origin"
git clone -q "$origin" "$TEST_TMPDIR/work"
cd "$TEST_TMPDIR/work"
pin=factory/cli/src/tbhbdev/install/go_asset.py
mkdir -p "${pin%/*}"
echo 'GO_RELEASE = "0.1.0"' >"$pin"
git add factory
git commit -qm 'Pin the first release'
reviewed=$(git rev-parse HEAD)
git push -q origin main
git switch -q -c unreviewed
git commit -q --allow-empty -m 'Not on main'
unreviewed=$(git rev-parse HEAD)
git switch -q main

mkdir "$TEST_TMPDIR/assets"
for name in tbhbdev-next_linux_amd64 tbhbdev-next_linux_arm64 tbhbdev-next_darwin_amd64 \
  tbhbdev-next_darwin_arm64 SHA256SUMS; do
  echo "$name" >"$TEST_TMPDIR/assets/$name"
done

run() { "$release" "$@" "$TEST_TMPDIR/assets"; }
refuses() {
  if "$@" 2>"$TEST_TMPDIR/error"; then
    echo "Expected a failure: $*" >&2
    exit 1
  fi
  grep -q "$MESSAGE" "$TEST_TMPDIR/error"
}
draft() { cat "$GH_STATE/factory_cli_v0.1.0/draft"; }

MESSAGE='not on reviewed main' refuses "$release" 0.1.0 "$unreviewed" "$TEST_TMPDIR/assets" draft
MESSAGE='checks .* did not pass' CHECKS=0 refuses "$release" 0.1.0 "$reviewed" "$TEST_TMPDIR/assets" draft
MESSAGE='Stale pin' refuses "$release" 0.1.1 "$reviewed" "$TEST_TMPDIR/assets" draft
[[ ! -d $GH_STATE ]]

# A rehearsal stops at a draft, and an incomplete draft is never published.
"$release" 0.1.0 "$reviewed" "$TEST_TMPDIR/assets" draft
state=$(draft)
[[ $state == true ]]
rm "$GH_STATE/factory_cli_v0.1.0/assets/tbhbdev-next_linux_arm64"
MESSAGE='expected assets' DROP=tbhbdev-next_linux_arm64 refuses \
  "$release" 0.1.0 "$reviewed" "$TEST_TMPDIR/assets" publish
state=$(draft)
[[ $state == true ]]

# The same commit retries the tag and the draft, then publishes once.
"$release" 0.1.0 "$reviewed" "$TEST_TMPDIR/assets" publish
state=$(draft)
[[ $state == false ]]
"$release" 0.1.0 "$reviewed" "$TEST_TMPDIR/assets" publish
peeled=$(git -C "$origin" rev-parse "refs/tags/factory/cli/v0.1.0^{commit}")
[[ $peeled == "$reviewed" ]]

# Another commit cannot take a version that already has a tag.
git commit -q --allow-empty -m 'Later'
git push -q origin main
later=$(git rev-parse HEAD)
MESSAGE='Tag factory/cli/v0.1.0 is at' refuses "$release" 0.1.0 "$later" "$TEST_TMPDIR/assets" publish
