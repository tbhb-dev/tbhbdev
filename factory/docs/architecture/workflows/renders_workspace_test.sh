#!/usr/bin/env bash

set -euo pipefail

runfiles=${RUNFILES_DIR:-${TEST_SRCDIR:?}}
diagrams=$runfiles/$1/diagrams
grep -Fq 'Contributor' "$diagrams/structurizr-Context.svg"
grep -Fq 'Temporal' "$diagrams/structurizr-Containers.svg"
grep -Fq 'Registry' "$diagrams/structurizr-Components.svg"
