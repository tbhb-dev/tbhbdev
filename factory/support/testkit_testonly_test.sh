#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

query_xml="$1"

grep -qF '<boolean name="testonly" value="true"/>' "$query_xml"
