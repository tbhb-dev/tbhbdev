#!/usr/bin/env bash
set -euo pipefail
# $1 is the uv version the repository pins. Any other uv is replaced.
case $(uv --version 2>/dev/null || true) in
"uv $1" | "uv $1 "*)
  echo ok
  exit
  ;;
esac
tool="uv@$1"
mise install "$tool" >&2
binary=$(mise which uv --tool "$tool")
mkdir -p "$HOME/.local/bin"
ln -sf "$binary" "$HOME/.local/bin/uv"
echo changed
