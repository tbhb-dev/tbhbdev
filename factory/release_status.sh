#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Bazel workspace status for a release build. It writes only stable keys, which
# come from the commit, so two builds of one commit are byte-identical.
set -eu
commit=$(git rev-parse HEAD)
version=${TBHBDEV_RELEASE_VERSION:-0.0.0-$(git rev-parse --short=12 HEAD)}
printf 'STABLE_TBHBDEV_BUILD_STAMP TBHB_VERSION=%s;TBHB_COMMIT=%s;\n' "$version" "$commit"
