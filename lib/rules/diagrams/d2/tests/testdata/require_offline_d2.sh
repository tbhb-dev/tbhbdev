#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

if [[ ${1:-} != --bundle=false ]]; then
  echo 'require_offline_d2: expected --bundle=false' >&2
  exit 1
fi
echo 'require_offline_d2: received --bundle=false' >&2
exit 42
