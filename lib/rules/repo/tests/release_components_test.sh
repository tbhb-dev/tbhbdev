#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Bazel reports output paths relative to its execution root in cquery.
# The workflow reads the index from the checkout, outside that root.
set -euo pipefail
workflow=${TEST_SRCDIR:?}/${WORKFLOW_RLOCATIONPATH:?}

if grep -q 'permission-workflows:' "$workflow"; then
  echo 'FAIL: the release App token must never request workflows permission' >&2
  exit 1
fi

# A contents-only release uses the current main tip. Fetch it after minting
# the App token so that step cannot make the checkout stale before tagging.
if ! awk '
  /^  release:$/ { in_release = 1; next }
  in_release && /^  [a-z]+:$/ { exit }
  in_release && /^      - name:/ {
    checkout = ($0 == "      - name: Checkout main with release history")
  }
  in_release && /^          permission-contents: write$/ { contents = 1 }
  in_release && contents && checkout && /^          ref: refs\/heads\/main$/ { main = 1 }
  in_release && main && /bash factory\/go-vanity\/release_component.sh / { release = 1 }
  END { exit !release }
' "$workflow"; then
  echo 'FAIL: The release job must check out the live main branch after minting the contents-only App token' >&2
  exit 1
fi

layout=$(awk '
  $0 == "      - name: Push the image by digest" { in_step = 1; next }
  in_step && /^      - name:/ { exit }
  in_step && /^          layout=/ { print }
' "$workflow")
# shellcheck disable=SC2016 # Match the literal workflow source.
expected='          layout="$(bazelisk info --config=ci bazel-bin)/${COMPONENT}/container/image_multiarch"'
if [[ $layout != "$expected" ]]; then
  echo 'FAIL: "Push the image by digest" must resolve the layout under the absolute Bazel bin path' >&2
  exit 1
fi

# --config=ci sets --remote_download_outputs=minimal, which leaves the binary in
# the remote cache. The upload step reads it from bazel-bin, so the build must
# download its top-level outputs.
build=$(awk '
  $0 == "      - name: Build the binary and its checksum" { in_step = 1; next }
  in_step && /^      - name:/ { exit }
  in_step { print }
' "$workflow")
if [[ $build != *'--config=ci'* || $build != *'--remote_download_outputs=toplevel'* ]]; then
  echo 'FAIL: "Build the binary and its checksum" must build with --config=ci --remote_download_outputs=toplevel' >&2
  exit 1
fi

# The binary is a cross build: Bazel writes it under a transitioned output
# folder, not bazel-bin. The upload step must read each path from cquery.
upload=$(awk '
  $0 == "      - name: Upload the binary and its checksum" { in_step = 1; next }
  in_step && /^  [a-z]+:$/ { exit }
  in_step { print }
' "$workflow")
# Join backslash continuations so a wrapped command reads as one line.
upload=${upload//\\$'\n'/}
for target in tbhbdev-deploy_linux_amd64 tbhbdev-deploy_linux_amd64_checksum; do
  if ! grep -Eq "bazelisk cquery .*--output=files +//factory/deploy:${target}( |\$)" <<<"$upload"; then
    echo "FAIL: \"Upload the binary and its checksum\" must read the path of ${target} from bazelisk cquery --output=files" >&2
    exit 1
  fi
done
if [[ $upload == *'bazel-bin'* ]]; then
  echo 'FAIL: "Upload the binary and its checksum" must not read from bazel-bin' >&2
  exit 1
fi

# V1: image job must push to the internal registry with environment secrets on main.
image_job=$(awk '
  /^  image:$/ { in_image = 1; next }
  in_image && /^  [a-z]+:$/ { exit }
  in_image { print }
' "$workflow")

if ! grep -Fq "if: github.ref == 'refs/heads/main'" <<<"$image_job"; then
  echo 'FAIL: image job must gate on github.ref == refs/heads/main' >&2
  exit 1
fi
if ! grep -Fq 'environment: component-release' <<<"$image_job"; then
  echo 'FAIL: image job must use environment component-release' >&2
  exit 1
fi
for secret in INTERNAL_REGISTRY_USERNAME INTERNAL_REGISTRY_PASSWORD; do
  if ! grep -Fq "secrets.${secret}" <<<"$image_job"; then
    echo "FAIL: image job must use environment secret ${secret}" >&2
    exit 1
  fi
done
# shellcheck disable=SC2016 # Match the literal workflow source.
if ! grep -Fq 'REPOSITORY: ${{ vars.INTERNAL_REGISTRY }}/tbhb-dev/tbhbdev-${{ matrix.service }}' <<<"$image_job"; then
  echo 'FAIL: image job must target the internal registry repository' >&2
  exit 1
fi
# shellcheck disable=SC2016 # Match the literal workflow source.
if ! grep -Fq -- '--repository "${REPOSITORY:-}"' <<<"$image_job"; then
  # shellcheck disable=SC2016 # Match the literal workflow source.
  echo 'FAIL: image_push must pass --repository "${REPOSITORY:-}"' >&2
  exit 1
fi
if ! grep -Fq 'tailscale/github-action@' <<<"$image_job"; then
  echo 'FAIL: image job must join the tailnet via tailscale/github-action' >&2
  exit 1
fi

cleanup_job=$(awk '
  /^  cleanup:$/ { in_cleanup = 1; next }
  in_cleanup && /^  [a-z]+:$/ { exit }
  in_cleanup { print }
' "$workflow")
if ! grep -Fq "github.event_name == 'workflow_dispatch'" <<<"$cleanup_job" || ! grep -Fq 'inputs.delete_public_internal_packages' <<<"$cleanup_job"; then
  echo 'FAIL: cleanup job must only run on workflow_dispatch with delete_public_internal_packages' >&2
  exit 1
fi
# shellcheck disable=SC2016 # Match the literal workflow source.
if ! grep -Fq '/orgs/$OWNER/packages/container/' <<<"$cleanup_job" || ! grep -Fq 'DELETE' <<<"$cleanup_job"; then
  echo 'FAIL: cleanup job must delete internal packages from GHCR once gated' >&2
  exit 1
fi
