#!/usr/bin/env bash

set -euo pipefail

runfiles=${RUNFILES_DIR:-${TEST_SRCDIR:?}}
diagrams=$runfiles/$1/diagrams
grep -Fq 'Contributor' "$diagrams/structurizr-WebContext.svg"
grep -Fq 'Web app' "$diagrams/structurizr-WebContext.svg"
grep -Fq 'Session' "$diagrams/structurizr-WebComponents.svg"
