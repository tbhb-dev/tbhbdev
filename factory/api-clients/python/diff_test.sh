#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

package=${3%/*}
"$1" generate --path "$2" --config "$3" --meta none --fail-on-warning \
  --custom-template-path "$package/templates" --output-path "$TEST_TMPDIR/factory_api_client"
diff -ru "$package/src/factory_api_client" "$TEST_TMPDIR/factory_api_client"
