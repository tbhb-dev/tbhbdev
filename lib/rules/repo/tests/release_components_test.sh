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
expected='          layout="$(bazelisk info --config=ci bazel-bin)/${COMPONENT}/container/${IMAGE_PREFIX:-}image_multiarch"'
if [[ $layout != "$expected" ]]; then
  echo 'FAIL: "Push the image by digest" must resolve the layout under the absolute Bazel bin path' >&2
  exit 1
fi

# The iOS and macOS images must report their release version before their digests can be promoted.
for pair in "iOS:bff-ios" "macOS:bff-macos"; do
  platform=${pair%%:*}
  service=${pair#*:}
  if ! awk -v platform="$platform" -v service="$service" '
    /^      - name:/ { in_check = ($0 == "      - name: Check the " platform " backend version") }
    in_check && index($0, "matrix.service == \047" service "\047") { matched = 1 }
    in_check && /steps.push.outputs.digest/ { digest = 1 }
    in_check && /steps.release.outputs.version/ { version = 1 }
    /^      - name: Upload release-image.json$/ { exit !(matched && digest && version) }
  ' "$workflow"; then
    echo "FAIL: the ${platform} backend version check must use the pushed digest and release version before upload" >&2
    exit 1
  fi
done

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

# The metrics component keeps its release tags under factory/github-metrics
# while its source is factory/metrics. The image job must look up the release
# tag of the former, build the latter, and upload release-image.json for the
# github-metrics image and Compose file.
if ! grep -Eq '^        service: \[.*\bmetrics\b.*\]$' "$workflow"; then
  echo 'FAIL: the image matrix must include metrics' >&2
  exit 1
fi
# Print the lines of a job-level env key, including the folded lines after it.
env_line() {
  awk -v key="      $1:" 'index($0, key) == 1 { print; if ($0 ~ />-$/) { while ((getline line) > 0 && line ~ /^        /) print line } exit }' "$workflow"
}
component_line=$(env_line COMPONENT)
repository_line=$(env_line REPOSITORY)
compose_line=$(env_line COMPOSE)
# shellcheck disable=SC2016 # Match the literal workflow source.
component_expr="matrix.service == 'metrics' && 'github-metrics'"
if [[ $component_line != *"$component_expr"* ]]; then
  echo 'FAIL: the metrics image job must look up its release tag under factory/github-metrics' >&2
  exit 1
fi
# BUILD_DIR is the service name for metrics, so it builds factory/metrics.
build_dir=$(awk '/^      BUILD_DIR: >-$/ { getline; print }' "$workflow")
if [[ $build_dir != *"startsWith(matrix.service, 'bff-') && 'bff' || matrix.service"* ]]; then
  echo 'FAIL: the metrics image must build from factory/metrics' >&2
  exit 1
fi
if [[ $repository_line != *"matrix.service == 'metrics' && 'github-metrics'"* ||
  $compose_line != *"matrix.service == 'metrics' && 'github-metrics'"* ]]; then
  echo 'FAIL: the metrics image job must publish the github-metrics image and Compose file' >&2
  exit 1
fi
release_job=$(awk '
  /^  release:$/ { in_release = 1; next }
  in_release && /^  [a-z]+:$/ { exit }
  in_release { print }
' "$workflow")
release_job=${release_job//\\$'\n'/}
# shellcheck disable=SC2016 # Match the literal workflow source.
if ! grep -Eq 'name == github-metrics' <<<"$release_job" ||
  ! grep -Eq 'release_component.sh "\$component" +--source factory/metrics "ops/apps/github-metrics/compose.yaml"' <<<"$release_job"; then
  echo 'FAIL: the release job must tag factory/github-metrics from the factory/metrics source and the github-metrics Compose file' >&2
  exit 1
fi
