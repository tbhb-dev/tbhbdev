#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:ignore textconv numstat

set -euo pipefail
# Counting logic and policy from tbhb-dev/rules at 0b12df1dd60e1f35a45695974d6a074ad47d86e7.
# Keep counting and branch exemptions in sync with lint/private/pr_size.sh.tpl.
# Keep pr-size-exempt.txt in sync with the rules copy too.
base=$1 head=$2 scc=$3 git=$4 policy=$5 default_ref=${6:-} python=$7
head_branch=${8:-} policy_base=$base
helper=${BASH_SOURCE[0]%/*}/pr-size-import
for tool in "$scc" "$git"; do
  if ! type -P -- "$tool" >/dev/null; then
    echo "pr_size_count: $tool missing or not executable" >&2
    exit 1
  fi
done
top=$("$git" rev-parse --show-toplevel)
cd "$top"
branch_exempt=false
if [[ -n $head_branch ]]; then
  while IFS= read -r pattern || [[ -n $pattern ]]; do
    [[ -z $pattern || $pattern == \#* ]] && continue
    # shellcheck disable=SC2053 # The policy contains globs.
    if [[ $head_branch == $pattern ]]; then
      branch_exempt=true
      break
    fi
  done < <("$git" show "$policy_base:.github/pr-size-exempt-branches.txt" 2>/dev/null || true)
fi
if [[ $branch_exempt == false && ${PR_AUTHOR:-} == 'tbhb-dev-renovate[bot]' ]]; then
  echo '{"code_lines": 0, "code_limit": 400, "raw_lines": 0, "raw_limit": 1500, "imported_lines": null, "failed": null, "branch_exempt": false}'
  exit 0
fi
# A repository's baseline PR is exempt while main's live tip is its single root
# commit and this PR's base is that commit. The root needs no trailer: the
# provisioning tool creates repositories with auto_init, so no root commit
# carries one.
# MAIN_TIP is a live API read the workflow passes in. A missing tip or a
# shallow clone means no exemption, and a run after main moves sees a
# different tip and applies the limit.
base_commit=$("$git" rev-parse --verify --quiet "$base^{commit}") || base_commit=
shallow=$("$git" rev-parse --is-shallow-repository) || shallow=true
root_count=0
if [[ -n $base_commit ]]; then
  root_count=$("$git" rev-list --count "$base_commit") || root_count=0
fi
if [[ $branch_exempt == false && -n $base_commit && $shallow == false && $root_count == 1 &&
  ${MAIN_TIP:-} == "$base_commit" ]]; then
  echo '{"code_lines": 0, "code_limit": 400, "raw_lines": 0, "raw_limit": 1500, "imported_lines": null, "failed": null, "branch_exempt": false}'
  exit 0
fi
# A clone's main can be hours old while the change holds a newer one, whose
# lines the pull request doesn't count. Take the newest main that head contains:
# from the fetched refs, then from later merges of main on the branch. A merge
# counts only if its subject names main and it descends from the main before it.
# Only local objects are read.
known=$("$git" merge-base "${default_ref:-$base}" "$head")
newest=$known
for ref in refs/remotes/origin/HEAD refs/remotes/origin/main; do
  fetched=$("$git" merge-base "$ref" "$head" 2>/dev/null) || continue
  if "$git" merge-base --is-ancestor "$newest" "$fetched"; then newest=$fetched; fi
done
merges_main="^(Merge (remote-tracking )?(branch )?'(origin/)?main'"
merges_main+='|[a-z]+(\([^)]*\))?: (merge (origin/)?main|bring main into)( |$))'
merges=$("$git" log --first-parent --merges --reverse --format='%P %s' "$newest..$head")
while read -r _ parent subject; do
  # An octopus merge leaves more parent ids in front of the subject.
  [[ $subject =~ $merges_main ]] || continue
  if "$git" merge-base --is-ancestor "$newest" "$parent"; then newest=$parent; fi
done <<<"$merges"
[[ $newest == "$known" ]] || default_ref=$newest
range="$base...$head"
if [[ -n $default_ref ]]; then
  # Use only changes from the base and default branch that HEAD already has.
  shared_base=$("$git" merge-base "$base" "$head")
  shared_default=$("$git" merge-base "$default_ref" "$head")
  if shared_merge=$("$git" merge-tree --write-tree --name-only --no-messages "$shared_base" "$shared_default"); then
    range="$shared_merge..$head"
  else
    [[ $? == 1 ]] || exit 1
    # Counting from the shared default commit would include the parent's lines.
    {
      echo "pr_size_count: $default_ref conflicts with $base in these files:"
      # The first output line is the tree id; the rest name the conflicted files.
      sed '1d;s/^/  /' <<<"$shared_merge"
      echo "The parent needs $default_ref merged into it first; merge it, then count again."
    } >&2
    exit 1
  fi
fi
work=$(mktemp -d "${TMPDIR:-/tmp}/pr-size.XXXXXX")
trap 'rm -rf "$work"' EXIT
mkdir "$work/full" "$work/added"
# PR_SIZE_EXEMPT holds more exemptions, as .gitattributes patterns with colons
# between them. Git reads them below the repository's .gitattributes, so a
# pr-size there wins.
: >"$work/exempt"
globs=${PR_SIZE_EXEMPT:-}:
while [[ -n $globs ]]; do
  glob=${globs%%:*} globs=${globs#*:}
  case $glob in
  '') ;;
  *[$' \t\r\n']* | '"'* | '!'*)
    echo "pr_size_count: PR_SIZE_EXEMPT has a pattern with whitespace, or with \" or ! at its start: $glob" >&2
    exit 1
    ;;
  *) printf '%s -pr-size\n' "$glob" >>"$work/exempt" ;;
  esac
done
paths=() raw_only=() prose=()
section=paths
while IFS= read -r line; do
  case $line in
  '' | '#'*) continue ;;
  '[raw-only]') section=languages ;;
  '[prose]') section=prose ;;
  *)
    case $section in
    paths) paths+=("$line") ;;
    prose) prose+=("$line") ;;
    languages) raw_only+=("$line") ;;
    esac
    ;;
  esac
done <"$policy"
scan() {
  "$scc" --no-config --no-gitignore --no-ignore --no-scc-ignore --count-ignore \
    --exclude-file '' --count-as-pattern '*/BUILD:Bazel:Bazel' \
    --count-as-pattern '*.bazel:Bazel:Bazel' --gen --format csv "$1"
}
code=0 raw=0 imported_lines=null
# Rename detection: a moved file counts only its edits. The per-file diffs
# below take both paths of a rename, or git would show the new path in full.
# An array in file order, because Bash 3.2 on macOS has no associative arrays.
renamed_from=() index=0
"$git" diff -M --diff-filter=AMTR --name-status -z "$range" >"$work/status"
: >"$work/files"
while IFS= read -r -d '' status; do
  old=
  IFS= read -r -d '' path
  if [[ $status == R* ]]; then
    old=$path
    IFS= read -r -d '' path
  fi
  renamed_from+=("$old")
  printf '%s\0' "$path" >>"$work/files"
done <"$work/status"
"$git" diff --no-renames --diff-filter=AMT --name-only -z "$range" \
  -- ':(glob)**/IMPORT-MAP.toml' >"$work/maps"
if [[ -s $work/maps ]]; then
  imported_lines=0
  "$python" -I "$helper" "$git" "$head" "$work/files" <"$work/maps" >"$work/imports"
  while IFS= read -r -d '' path; do
    stat=$("$git" --literal-pathspecs diff --no-ext-diff --no-textconv --numstat "$range" -- "$path")
    IFS=$'\t' read -r additions _ <<<"$stat"
    [[ $additions == - ]] || imported_lines=$((imported_lines + additions))
  done <"$work/imports"
fi
while IFS= read -r -d '' path; do
  old=${renamed_from[index++]}
  exempt=0
  for pattern in "${paths[@]}"; do
    # shellcheck disable=SC2053 # The policy contains globs.
    if [[ $path == $pattern || /$path == $pattern || ${path##*/} == $pattern ]]; then
      exempt=1
      break
    fi
  done
  ((exempt)) && continue
  attributes=$("$git" check-attr linguist-generated linguist-vendored -- "$path")
  if awk -F': ' '$NF == "set" || $NF == "true" {found=1} END {exit !found}' <<<"$attributes"; then continue; fi
  # A repository exempts its own paths with -pr-size in .gitattributes. The
  # base's file decides, so a pull request can't exempt itself.
  attributes=$("$git" -c core.attributesFile="$work/exempt" check-attr --source="$policy_base" pr-size -- "$path")
  if [[ $attributes == *': pr-size: unset' ]]; then continue; fi
  specs=("$path")
  [[ -z $old ]] || specs=("$old" "$path")
  stat=$("$git" --literal-pathspecs diff -M --no-ext-diff --no-textconv --numstat "$range" -- "${specs[@]}")
  [[ $stat == -* ]] && continue
  name=${path##*/}
  "$git" show "$head:$path" >"$work/full/$name"
  full=$(scan "$work/full/$name")
  [[ $full == *'(gen)'* ]] && continue
  IFS=, read -r language _ < <(sed -n '2p' <<<"$full") || true
  for pattern in "${prose[@]}"; do
    # shellcheck disable=SC2053 # Prose language globs.
    if [[ $language == $pattern ]]; then
      exempt=1
      break
    fi
  done
  ((exempt)) && continue
  "$git" --literal-pathspecs diff --no-ext-diff --no-textconv -M --unified=0 "$range" -- "${specs[@]}" |
    awk '/^@@/ {hunk=1; next} hunk && /^\+/ {print substr($0,2)}' >"$work/added/$name"
  count=$(wc -l <"$work/added/$name")
  raw=$((raw + count))
  added=$(scan "$work/added/$name")
  IFS=, read -r language _ amount _ < <(sed -n '2p' <<<"$added") || true
  for pattern in "${raw_only[@]}"; do
    # shellcheck disable=SC2053 # Language mappings are globs too.
    if [[ $language == $pattern ]]; then
      amount=0
      break
    fi
  done
  code=$((code + ${amount:-0}))
done <"$work/files"
failed=null
if [[ $branch_exempt == false ]]; then
  if ((code > 400)); then
    failed='"code"'
  elif ((raw > 1500)); then
    failed='"raw"'
  fi
fi
printf '{"code_lines": %d, "code_limit": 400, "raw_lines": %d, "raw_limit": 1500, "imported_lines": %s, "failed": %s, "branch_exempt": %s}\n' "$code" "$raw" "$imported_lines" "$failed" "$branch_exempt"
