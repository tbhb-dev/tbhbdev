#!/usr/bin/env bash
# Advance a class's candidate ref forward-only with a signed commit, or promote
# its stable ref after two passing apply-mode canary runs (an ok line, then changed=0).
set -euo pipefail

die() {
  echo "canary-gate: $*" >&2
  exit 1
}

fetch_ref() {
  local repo=$1 remote=$2 ref=$3
  local short=${ref#refs/heads/}
  if git -C "$repo" ls-remote --exit-code --heads "$remote" "$short" >/dev/null 2>&1; then
    git -C "$repo" fetch "$remote" "${ref}:refs/remotes/${remote}/${short}" >/dev/null 2>&1
    git -C "$repo" rev-parse --verify "refs/remotes/${remote}/${short}^{commit}"
  fi
}

class_ref() {
  local class=$1 channel=$2
  if [[ $class == linux ]]; then
    printf 'refs/heads/%s\n' "$channel"
  else
    printf 'refs/heads/%s/%s\n' "$class" "$channel"
  fi
}

cmd_candidate() {
  local repo=. class='' source=''
  while (($# > 0)); do
    case "$1" in
    --repo)
      repo=$2
      shift 2
      ;;
    --class)
      class=$2
      shift 2
      ;;
    --source)
      source=$2
      shift 2
      ;;
    *) die "unknown option: $1" ;;
    esac
  done

  [[ $class =~ ^[a-z0-9_-]+$ ]] || die "invalid class: ${class:-<empty>}"
  [[ -n $source ]] || die "--source is required"
  local ref
  ref=$(class_ref "$class" candidate)

  local source_sha current_sha new_sha
  source_sha=$(git -C "$repo" rev-parse --verify "${source}^{commit}")
  current_sha=$(fetch_ref "$repo" origin "$ref")

  if [[ -n $current_sha ]]; then
    if git -C "$repo" merge-base --is-ancestor "$source_sha" "$current_sha"; then
      echo "canary-gate: $ref already contains $source_sha"
      return 0
    fi
    new_sha=$(
      printf 'convergence(%s): advance candidate to %s\n' "$class" "$source_sha" |
        git -C "$repo" commit-tree "${source_sha}^{tree}" -p "$current_sha" -p "$source_sha" -S
    )
    git -C "$repo" merge-base --is-ancestor "$current_sha" "$new_sha" ||
      die "$ref move is not forward-only"
  else
    new_sha=$(
      printf 'convergence(%s): initialize candidate at %s\n' "$class" "$source_sha" |
        git -C "$repo" commit-tree "${source_sha}^{tree}" -p "$source_sha" -S
    )
  fi

  git -C "$repo" verify-commit "$new_sha" >/dev/null 2>&1 ||
    die "signed commit verification failed for $new_sha"
  git -C "$repo" push origin "${new_sha}:${ref}"
}

cmd_stable() {
  local repo=. class='' log=''
  while (($# > 0)); do
    case "$1" in
    --repo)
      repo=$2
      shift 2
      ;;
    --class)
      class=$2
      shift 2
      ;;
    --log)
      log=$2
      shift 2
      ;;
    *) die "unknown option: $1" ;;
    esac
  done

  [[ $class =~ ^[a-z0-9_-]+$ ]] || die "invalid class: ${class:-<empty>}"
  [[ -n $log ]] || die "--log is required"
  local candidate_ref ref
  candidate_ref=$(class_ref "$class" candidate)
  ref=$(class_ref "$class" stable)

  local candidate_sha current_stable
  candidate_sha=$(fetch_ref "$repo" origin "$candidate_ref")
  [[ -n $candidate_sha ]] || die "$candidate_ref not found on origin"
  git -C "$repo" verify-commit "$candidate_sha" >/dev/null 2>&1 ||
    die "$candidate_ref ($candidate_sha) failed signature verification"

  if ! python3 -c '
import json
import sys

commit, log_path = sys.argv[1], sys.argv[2]
text = sys.stdin.read() if log_path == "-" else open(log_path, encoding="utf-8").read()
entries = []
for idx, raw in enumerate(text.splitlines()):
    line = raw.strip()
    if not line:
        continue
    entry = json.loads(line)
    if entry.get("commit") == commit:
        entries.append((entry.get("run", 0), idx, entry))

entries.sort(key=lambda item: (item[0], item[1]))
ok_streak = 0
eligible = False
for _, _, entry in entries:
    if (
        entry.get("ok") is True
        and entry.get("check") is False
        and entry.get("failed", 0) == 0
        and entry.get("unreachable", 0) == 0
    ):
        ok_streak += 1
        if ok_streak >= 2 and entry.get("changed", 0) == 0:
            eligible = True
    else:
        ok_streak = 0
        eligible = False

if not eligible:
    print(f"canary-gate: {commit} has not passed two canary runs yet", file=sys.stderr)
    sys.exit(1)
' "$candidate_sha" "$log"
  then
    echo "canary-gate: leaving $ref unmoved"
    return 0
  fi

  current_stable=$(fetch_ref "$repo" origin "$ref")
  if [[ -n $current_stable ]]; then
    if [[ $current_stable == "$candidate_sha" ]]; then
      echo "canary-gate: $ref already at $candidate_sha"
      return 0
    fi
    git -C "$repo" merge-base --is-ancestor "$current_stable" "$candidate_sha" ||
      die "$ref move to $candidate_sha is not forward-only from $current_stable"
  fi

  git -C "$repo" push origin "${candidate_sha}:${ref}"
}

(($# >= 1)) || die "subcommand required: candidate or stable"
subcommand=$1
shift
case "$subcommand" in
candidate) cmd_candidate "$@" ;;
stable) cmd_stable "$@" ;;
*) die "unknown subcommand: $subcommand" ;;
esac
