#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Check the release-rules tag job configuration and rehearse its tag script
# against a bare Git remote that rejects any tag whose .github/workflows tree
# differs from refs/heads/main (modeling GitHub's workflows-permission check).
set -euo pipefail

workflow=${TEST_SRCDIR:?}/${WORKFLOW_RLOCATIONPATH:?}
git_bin=${TEST_SRCDIR:?}/${GIT_RLOCATIONPATH:?}

scratch=${TEST_TMPDIR:?}/release-rules
mkdir -p "$scratch/bin"
ln -s "$git_bin" "$scratch/bin/git"
export PATH=$scratch/bin:$PATH

tag_job=$(awk '
  /^  tag:$/ { in_tag = 1; next }
  in_tag && /^  [a-z]+:$/ { exit }
  in_tag { print }
' "$workflow")

if [[ -z $tag_job ]]; then
  echo 'FAIL: workflow is missing the tag job' >&2
  exit 1
fi

if grep -Eq 'workflows:|permission-workflows:' <<<"$tag_job"; then
  echo 'FAIL: the tag job must never request workflows permission' >&2
  exit 1
fi

if ! awk '
  /^    permissions:$/ { in_perm = 1; next }
  in_perm && /^    [a-z]+:/ { exit }
  in_perm && /^      contents: write$/ { found = 1 }
  END { exit !found }
' <<<"$tag_job"; then
  echo 'FAIL: the tag job must request contents: write permission' >&2
  exit 1
fi

if ! awk '
  /^      - name: Checkout main with release history$/ { in_checkout = 1; next }
  in_checkout && /^      - name:/ { exit }
  in_checkout && /^          ref: refs\/heads\/main$/ { ref_main = 1 }
  in_checkout && /^          fetch-depth: 0$/ { depth = 1 }
  in_checkout && /^          token: \$\{\{ github\.token \}\}$/ { token = 1 }
  in_checkout && /^          persist-credentials: true$/ { creds = 1 }
  END { exit !(ref_main && depth && token && creds) }
' <<<"$tag_job"; then
  echo 'FAIL: the tag job must check out refs/heads/main with full history and github.token' >&2
  exit 1
fi

comments=$(grep -E '^[[:space:]]*#' <<<"$tag_job" || true)
if [[ $comments != *GITHUB_TOKEN* || $comments != *refs/heads/main* || $comments != *.github/workflows* ]]; then
  echo 'FAIL: the tag job comments must state GITHUB_TOKEN pushes the tag and why tagging refs/heads/main may tag .github/workflows changes' >&2
  exit 1
fi

step=$(awk '
  $0 == "      - name: Create the next annotated tag" { in_step = 1; next }
  in_step && /^  [a-z]+:$/ { exit }
  in_step && /^      - name:/ { exit }
  in_step && /^        run: \|$/ { in_run = 1; next }
  in_run { sub(/^          /, ""); print }
' "$workflow")

if [[ -z $step ]]; then
  echo 'FAIL: the tag job has no "Create the next annotated tag" run script' >&2
  exit 1
fi

export GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL=/dev/null GIT_TEMPLATE_DIR=
export GIT_AUTHOR_NAME=Rehearsal GIT_AUTHOR_EMAIL=rehearsal@example.com
export GIT_COMMITTER_NAME=Rehearsal GIT_COMMITTER_EMAIL=rehearsal@example.com

install_hook() {
  local origin=$1
  mkdir -p "$origin/hooks"
  cat >"$origin/hooks/pre-receive" <<'HOOK'
#!/usr/bin/env bash
set -euo pipefail
while read -r old new ref; do
  [[ $ref == refs/tags/* ]] || continue
  if [[ $old =~ [^0] ]]; then
    printf 'Tag already exists: %s\n' "$ref" >&2
    exit 1
  fi
  if ! git diff --quiet refs/heads/main "$new^{commit}" -- .github/workflows; then
    printf 'refusing to allow a GitHub App to create or update workflow without workflows permission: %s\n' "$ref" >&2
    exit 1
  fi
done
HOOK
  chmod +x "$origin/hooks/pre-receive"
}

run_step() {
  local out=$1 sha=$2
  : >"$out"
  GITHUB_OUTPUT=$out GITHUB_SHA=$sha bash -euo pipefail -c "$step"
}

# Case 1: Repro of run 49364222559 where an older untagged lib/rules commit
# predates a later .github/workflows edit on main.
origin=$scratch/origin
work=$scratch/work
git init -q --bare --initial-branch=main "$origin"
install_hook "$origin"
git clone -q "$origin" "$work" 2>/dev/null

cd "$work"
mkdir -p .github/workflows lib/rules
cat >.github/workflows/release-rules.yml <<'EOF'
name: release-rules
EOF
cat >.github/workflows/release-components.yml <<'EOF'
name: release-components
EOF
cat >lib/rules/a.bzl <<'EOF'
# v0
EOF
cat >lib/rules/README.md <<'EOF'
# rules
EOF
git add -A
git commit -qm 'feat(rules): add shared rules'
git tag -a lib/rules/v0.1.0 -m 'Bazel rules v0.1.0' HEAD
git push -q origin main
git push -q origin refs/tags/lib/rules/v0.1.0

printf '# v1\n' >>lib/rules/a.bzl
printf '# change 1\n' >>.github/workflows/release-components.yml
git commit -qam 'fix(ci): update rules and release-components'

printf '# change 2\n' >>.github/workflows/release-components.yml
git commit -qam 'fix(release): update release-components'

printf '# v2\n' >>lib/rules/a.bzl
git commit -qam 'fix(rules): update a.bzl'
git push -q origin main

git fetch -q origin main --tags
git checkout -q --detach origin/main
tip=$(git rev-parse HEAD)

run_step "$scratch/out1" "$tip"
if [[ $(<"$scratch/out1") != "tag=lib/rules/v0.1.1" ]]; then
  echo "FAIL: expected tag=lib/rules/v0.1.1, got '$(<"$scratch/out1")'" >&2
  exit 1
fi
tagged=$(git --git-dir="$origin" rev-parse 'refs/tags/lib/rules/v0.1.1^{commit}')
if [[ $tagged != "$tip" ]]; then
  echo 'FAIL: lib/rules/v0.1.1 must point at the live main tip' >&2
  exit 1
fi
tag_type=$(git --git-dir="$origin" cat-file -t refs/tags/lib/rules/v0.1.1)
if [[ $tag_type != "tag" ]]; then
  echo 'FAIL: lib/rules/v0.1.1 must be an annotated tag' >&2
  exit 1
fi
tag_subject=$(git --git-dir="$origin" tag -l --format='%(contents:subject)' lib/rules/v0.1.1)
if [[ $tag_subject != "Bazel rules v0.1.1" ]]; then
  echo 'FAIL: unexpected tag message on lib/rules/v0.1.1' >&2
  exit 1
fi
if git --git-dir="$origin" rev-parse -q --verify refs/tags/lib/rules/v0.1.2 >/dev/null 2>&1; then
  echo 'FAIL: expected a single tag lib/rules/v0.1.1, not lib/rules/v0.1.2' >&2
  exit 1
fi

# Case 2: Idempotent rerun with no new rules changes.
run_step "$scratch/out2" "$tip"
if [[ $(<"$scratch/out2") != "tag=lib/rules/v0.1.1" ]]; then
  echo "FAIL: rerun expected tag=lib/rules/v0.1.1, got '$(<"$scratch/out2")'" >&2
  exit 1
fi
if git --git-dir="$origin" rev-parse -q --verify refs/tags/lib/rules/v0.1.2 >/dev/null 2>&1; then
  echo 'FAIL: rerun must not create a new tag' >&2
  exit 1
fi

# Case 3: README-only change under lib/rules does not cut a new tag.
git checkout -q main
printf 'more docs\n' >>lib/rules/README.md
git commit -qam 'docs(rules): update README'
git push -q origin main
git checkout -q --detach origin/main
tip=$(git rev-parse HEAD)

run_step "$scratch/out3" "$tip"
if [[ $(<"$scratch/out3") != "tag=lib/rules/v0.1.1" ]]; then
  echo "FAIL: README-only change expected tag=lib/rules/v0.1.1, got '$(<"$scratch/out3")'" >&2
  exit 1
fi
if git --git-dir="$origin" rev-parse -q --verify refs/tags/lib/rules/v0.1.2 >/dev/null 2>&1; then
  echo 'FAIL: README-only change must not create a new tag' >&2
  exit 1
fi

# Case 4: Bootstrap with no prior lib/rules/v* tags and a subsequent workflow edit.
origin_boot=$scratch/origin-bootstrap
work_boot=$scratch/work-bootstrap
git init -q --bare --initial-branch=main "$origin_boot"
install_hook "$origin_boot"
git clone -q "$origin_boot" "$work_boot" 2>/dev/null

cd "$work_boot"
printf '# repo\n' >README.md
git add README.md
git commit -qm 'chore: init repo'

mkdir -p .github/workflows lib/rules
cat >.github/workflows/release-rules.yml <<'EOF'
name: release-rules
EOF
cat >lib/rules/a.bzl <<'EOF'
# v0
EOF
git add -A
git commit -qm 'feat(rules): add rules'

printf '# workflow edit\n' >>.github/workflows/release-rules.yml
git commit -qam 'ci: edit release-rules workflow'
git push -q origin main

git fetch -q origin main --tags
git checkout -q --detach origin/main
boot_tip=$(git rev-parse HEAD)

run_step "$scratch/out4" "$boot_tip"
if [[ $(<"$scratch/out4") != "tag=lib/rules/v0.1.0" ]]; then
  echo "FAIL: bootstrap expected tag=lib/rules/v0.1.0, got '$(<"$scratch/out4")'" >&2
  exit 1
fi
boot_tagged=$(git --git-dir="$origin_boot" rev-parse 'refs/tags/lib/rules/v0.1.0^{commit}')
if [[ $boot_tagged != "$boot_tip" ]]; then
  echo 'FAIL: bootstrap lib/rules/v0.1.0 must point at the live main tip' >&2
  exit 1
fi
