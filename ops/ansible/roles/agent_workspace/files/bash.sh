#!/usr/bin/env bash
set -euo pipefail
mode=$1
version=5.3
tool="conda:bash@$version"
link="$HOME/.local/bin/bash"

pinned=0
if mise ls --global --current --installed --no-header conda:bash 2>/dev/null |
  awk -v v="$version" '$1 == "conda:bash" && $NF == v { found = 1 } END { exit !found }'; then
  pinned=1
fi

binary=""
if ((pinned)); then
  install_dir=$(mise where "$tool" 2>/dev/null || true)
  if [[ -n $install_dir && -x $install_dir/bin/bash ]]; then
    binary="$install_dir/bin/bash"
  fi
fi

if [[ -n $binary && -L $link ]]; then
  current=$(readlink "$link")
  if [[ $current == "$binary" ]]; then
    echo ok
    exit
  fi
fi

if [[ $mode == check ]]; then
  echo changed
  exit
fi

if [[ -z $binary ]]; then
  MISE_LOCKFILE_PLATFORMS=macos-arm64,linux-arm64,linux-x64 \
    mise use --global "$tool" >&2
  install_dir=$(mise where "$tool")
  binary="$install_dir/bin/bash"
  [[ -x $binary ]] || {
    echo "installed bash binary missing or not executable: $binary" >&2
    exit 1
  }
fi

mkdir -p "$HOME/.local/bin"
ln -sfn "$binary" "$link"
echo changed
