#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

contract=$(realpath "$1")
marker=$(realpath "$2")
client=$(dirname "$marker")
generator=openapi-python-client==0.30.0
# Outside the checkout tree, so Ruff finds no repository configuration to format with.
out=$(mktemp -d /tmp/generate_test.XXXXXX)
trap 'rm -rf "$out"' EXIT
cd "$out"
uv tool run "$generator" generate --path "$contract" >/dev/null
# The committed client drops the generated package re-exports and keeps its own pyproject.toml.
diff -r -x __init__.py -x py.typed "factory-api-client/factory_api_client" "$client" || {
  echo "Regenerate the Python client using factory/api-clients/README.md." >&2
  exit 1
}
