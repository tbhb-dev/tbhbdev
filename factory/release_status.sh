#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Bazel workspace status for a release build. It writes only stable keys, which
# come from the commit, so two builds of one commit are byte-identical. A
# release workflow sets TBHBDEV_RELEASE_VERSION to stamp the version it tags.
commit=$(git rev-parse --short=12 HEAD)
echo "STABLE_TBHBDEV_VERSION ${TBHBDEV_RELEASE_VERSION:-0.0.0-${commit}}"
