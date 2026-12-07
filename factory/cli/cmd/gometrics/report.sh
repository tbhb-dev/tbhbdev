#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Prints the design metrics of a Go module with the Go SDK that Bazel pins, so
# that the base and head reports of a pull request use one go command.
set -euo pipefail

runfiles="${RUNFILES_DIR:-$0.runfiles}"
go="${runfiles}/${GO_COMMAND:?}"
PATH="$(dirname "${go}"):${PATH}"
GOROOT="$(dirname "$(dirname "${go}")")"
export PATH GOROOT GOTOOLCHAIN=local
exec "${runfiles}/${GOMETRICS:?}" "$@"
