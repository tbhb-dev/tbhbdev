#!/usr/bin/env bash

set -euo pipefail

runfiles=${RUNFILES_DIR:-${TEST_SRCDIR:?}}
exports=$runfiles/$1/diagrams
grep -Fq 'Contributor' "$exports/structurizr-Context.svg"
grep -Fq 'Factory' "$exports/structurizr-Context.svg"
grep -Fq 'Session' "$exports/structurizr-Components.svg"
