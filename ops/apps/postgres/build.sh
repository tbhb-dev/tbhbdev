#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
set -euo pipefail

script_path=$(readlink -f "${BASH_SOURCE[0]}")
script_dir=$(cd "$(dirname "${script_path}")" && pwd)
image_tag=${1:-shared-postgres:latest}
source_commit=${SOURCE_COMMIT:-$(git -C "${script_dir}" rev-parse HEAD)}

docker build \
  --build-arg "SOURCE_COMMIT=${source_commit}" \
  --tag "${image_tag}" \
  - <"${script_dir}/Dockerfile"

image_digest=$(docker image inspect --format '{{.Id}}' "${image_tag}")

printf 'source_commit=%s\n' "${source_commit}"
printf 'image_digest=%s\n' "${image_digest}"
