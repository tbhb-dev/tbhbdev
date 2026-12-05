#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

lib_query="$1"
factory_query="$2"

grep -qF '<string value="//products/..."/>' "$lib_query"
grep -qF '<string value="//lib/..."/>' "$lib_query"
grep -qF '<string value="//factory/..."/>' "$lib_query"
grep -qF '<string value="//factory/..."/>' "$factory_query"
if grep -E "//products|public" "$factory_query" >/dev/null; then exit 1; fi
if grep -E '<rule-input name="//(factory|products)[:/]' "$lib_query" >/dev/null; then exit 1; fi

grep -qF 'package(default_visibility = ["//factory:__subpackages__"])' factory/BUILD.bazel
if grep -F "//products" factory/BUILD.bazel >/dev/null; then exit 1; fi

grep -qF 'timeout = "short"' factory/go.bzl
if find factory -type d \( -name core -o -name shell \) | grep -q .; then exit 1; fi
