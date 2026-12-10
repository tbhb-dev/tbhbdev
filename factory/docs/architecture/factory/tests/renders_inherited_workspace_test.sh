#!/usr/bin/env bash

set -euo pipefail

runfiles=${RUNFILES_DIR:-${TEST_SRCDIR:?}}
diagram=$runfiles/$1/diagrams/structurizr-context.svg
grep -Fq 'Contributor' "$diagram"
grep -Fq 'Example subsystem' "$diagram"
