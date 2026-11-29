#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# Runs the test cases of the tbhbdev Vale rules with Vale's own test command.
# Each rule in .vale/tbhbdev has a .test.yml file in its tests folder, and
# --coverage fails a rule that no case exercises.

set -euo pipefail

vale="$PWD/${1:?missing pinned Vale runfile}"
cd .vale
exec "$vale" --no-global test --coverage tbhbdev tbhbdev/tests
