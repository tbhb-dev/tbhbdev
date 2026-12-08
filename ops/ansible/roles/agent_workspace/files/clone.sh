#!/usr/bin/env bash
set -euo pipefail
repo=$1
path=$2
anonymous=$3
url="https://github.com/$repo.git"
credentials=(-c credential.helper=)
if [[ $anonymous == true ]]; then
  export GIT_TERMINAL_PROMPT=0
else
  credentials+=(-c 'credential.helper=!gh auth git-credential')
fi
workspace_git() {
  git -C "$path" "$@"
}
if [[ ! -e $path ]]; then
  mkdir -p "${path%/*}"
  git "${credentials[@]}" clone --quiet "$url" "$path"
  echo changed
  exit
fi
changed=false
origin=$(workspace_git config --get remote.origin.url || true)
if [[ $origin != "$url" ]]; then
  if workspace_git remote get-url origin >/dev/null 2>&1; then
    workspace_git remote set-url origin "$url"
  else
    workspace_git remote add origin "$url"
  fi
  changed=true
fi
default=$(workspace_git symbolic-ref --short refs/remotes/origin/HEAD)
branch=$(workspace_git symbolic-ref --quiet --short HEAD || true)
status=$(workspace_git status --porcelain --untracked-files=no)
if [[ $branch != "${default#origin/}" || -n $status ]]; then
  if [[ $changed == true ]]; then
    echo changed
  else
    echo ok
  fi
  exit
fi
if [[ $anonymous == true ]]; then
  # Use the anonymous URL even if an existing origin names another transport.
  workspace_git "${credentials[@]}" fetch --quiet "$url" '+refs/heads/*:refs/remotes/origin/*'
else
  workspace_git "${credentials[@]}" fetch --quiet origin
fi
head=$(workspace_git rev-parse HEAD)
tip=$(workspace_git rev-parse "$default")
if [[ $head == "$tip" ]]; then
  if [[ $changed == true ]]; then
    echo changed
  else
    echo ok
  fi
  exit
fi
if workspace_git merge-base --is-ancestor HEAD "$default"; then
  workspace_git merge --ff-only --quiet "$default"
  echo changed
else
  code=$?
  [[ $code == 1 ]] || exit "$code"
  if [[ $changed == true ]]; then
    echo changed
  else
    echo ok
  fi
fi
