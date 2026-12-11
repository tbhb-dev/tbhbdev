#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Rehearses the release flow before merge, without Bazel or the network:
# - release_component.sh tags a temporary repository whose newest commit edits a
#   workflow file, under a hook that refuses a tag whose workflows differ from main;
# - the layout path the push step computes resolves to the index of a checked-in
#   image layout fixture, from a directory that is not the Bazel execution root.
# Run it from anywhere: bash lib/rules/repo/tests/release_flow_check.sh
set -euo pipefail

root=$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)
workflow=$root/.github/workflows/release-components.yml
tmp=$(mktemp -d "${TMPDIR:-/tmp}/release-flow.XXXXXX")
trap 'rm -rf "$tmp"' EXIT
export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
export GIT_AUTHOR_NAME=Rehearsal GIT_AUTHOR_EMAIL=rehearsal@example.com
export GIT_COMMITTER_NAME=Rehearsal GIT_COMMITTER_EMAIL=rehearsal@example.com

# The tag step: the component changed, then a later merge edited a workflow.
origin=$tmp/origin
git init -q --bare --initial-branch=main "$origin"
mkdir -p "$origin/hooks"
cat >"$origin/hooks/pre-receive" <<'HOOK'
#!/usr/bin/env bash
set -euo pipefail
while read -r _ new ref; do
  [[ $ref == refs/tags/* ]] || continue
  if ! git diff --quiet refs/heads/main "$new^{commit}" -- .github/workflows; then
    echo "Workflow permission required: $ref" >&2
    exit 1
  fi
done
HOOK
chmod +x "$origin/hooks/pre-receive"
git clone -q "$origin" "$tmp/work"
cd "$tmp/work"
mkdir -p factory/a .github/workflows
: >factory/a/f.txt
printf 'name: release\n' >.github/workflows/release.yml
git add -A
git commit -qm 'feat(a): add the component (#1)'
printf 'x\n' >>.github/workflows/release.yml
git commit -qam 'fix(ci): edit the release workflow (#2)'
git push -q origin main
tip=$(git rev-parse HEAD)
if ! bash "$root/factory/go-vanity/release_component.sh" factory/a; then
  echo 'FAIL: release_component.sh could not tag a main tip whose newest commit edits a workflow' >&2
  exit 1
fi
tagged=$(git --git-dir="$origin" rev-parse 'refs/tags/factory/a/v0.1.0^{commit}')
if [[ $tagged != "$tip" ]]; then
  echo "FAIL: the tag points at $tagged, not the main tip $tip" >&2
  exit 1
fi

# The push step: the layout line of the workflow, with Bazel's bin directory
# outside the checkout. A relative path would not resolve from here.
bin=$tmp/execroot/bazel-out/bin
COMPONENT=factory/db
mkdir -p "$bin/$COMPONENT/container" "$tmp/bin" "$tmp/checkout"
cp -R "$root/lib/rules/repo/tests/testdata/release_layout" "$bin/$COMPONENT/container/image_multiarch"
# shellcheck disable=SC2016 # The stub's own shell expands $1.
printf '#!/usr/bin/env bash\n[[ $1 == info ]] && echo "%s"\n' "$bin" >"$tmp/bin/bazelisk"
chmod +x "$tmp/bin/bazelisk"
line=$(awk '
  $0 == "      - name: Push the image by digest" { in_step = 1; next }
  in_step && /^      - name:/ { exit }
  in_step && /^          layout=/ { print }
' "$workflow")
if [[ -z $line ]]; then
  echo 'FAIL: "Push the image by digest" does not resolve a layout' >&2
  exit 1
fi
cd "$tmp/checkout"
export COMPONENT PATH="$tmp/bin:$PATH"
layout= # Assigned by the workflow line below.
eval "$line"
if [[ $layout != /* || ! -f $layout/index.json ]]; then
  echo "FAIL: the layout path '$layout' does not resolve to an index.json from the checkout" >&2
  exit 1
fi
digest=$(jq -r '.manifests[0].digest' "$layout/index.json")
printf 'name: db\n' >compose.yaml
bash "$root/.github/release-image.sh" "$layout" ghcr.io/example/db "$digest" "$digest" out.json compose.yaml
jq -e --arg d "$digest" '.digest == $d' out.json >/dev/null
echo 'The release flow rehearsal passed.'
