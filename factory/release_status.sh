#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Bazel workspace status for a release build. It writes only stable keys, which
# come from the commit, so two builds of one commit are byte-identical.
full_commit=$(git rev-parse HEAD)
short_commit=$(git rev-parse --short=12 HEAD)
echo "STABLE_TBHBDEV_VERSION 0.0.0-${short_commit}"
echo "STABLE_TBHBDEV_COMMIT ${full_commit}"
