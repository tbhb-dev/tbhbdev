#!/bin/sh
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
#
# Healthy when `current` names this image's digest and port 3000 serves the files.
#
# Usage: check.sh SITE_DIR
#   IMAGE  the image reference, pinned by digest (name@sha256:...)
set -eu

target=$(readlink "$1/current")
[ "$target" = "${IMAGE##*@sha256:}" ]
wget -q -O /dev/null http://127.0.0.1:3000/version.json
