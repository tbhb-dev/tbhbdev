#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

lib_query="$1"
factory_query="$2"
package_inventory="$3"

grep -qF '<string value="//products/..."/>' "$lib_query"
grep -qF '<string value="//lib/..."/>' "$lib_query"
grep -qF '<string value="//factory/..."/>' "$lib_query"
grep -qF '<string value="//factory/..."/>' "$factory_query"
if grep -E "//products|public" "$factory_query" >/dev/null; then exit 1; fi
if grep -E '<rule-input name="//(factory|products)[:/]' "$lib_query" >/dev/null; then exit 1; fi

grep -qF 'package(default_visibility = ["//factory:__subpackages__"])' factory/BUILD.bazel
if grep -F "//products" factory/BUILD.bazel >/dev/null; then exit 1; fi

grep -qF 'timeout = "short"' factory/go.bzl
while IFS= read -r package_path; do
  case "/$package_path/" in
  */core/* | */shell/*)
    printf 'Forbidden factory package path: %s\n' "$package_path" >&2
    exit 1
    ;;
  esac
done <"$package_inventory"
