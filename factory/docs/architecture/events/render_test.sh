#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

runfiles=${RUNFILES_DIR:-${TEST_SRCDIR:?}}
diagrams=$runfiles/$1/diagrams
grep -Fq 'Contributor' "$diagrams/structurizr-Context.svg"
grep -Fq 'Events service' "$diagrams/structurizr-Context.svg"
grep -Fq 'tbhbdev-events' "$diagrams/structurizr-Containers.svg"
grep -Fq 'internal/adapters/httpserver' "$diagrams/structurizr-Components.svg"
grep -Fq 'internal/adapters/httpin' "$diagrams/structurizr-Components.svg"
grep -Fq 'envelope]' "$diagrams/structurizr-Components.svg"
