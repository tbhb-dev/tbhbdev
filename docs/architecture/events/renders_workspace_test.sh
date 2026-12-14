#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

runfiles=${RUNFILES_DIR:-${TEST_SRCDIR:?}}
diagrams=$runfiles/$1/diagrams
grep -Fq 'data-qualified-name="Contributor"' "$diagrams/structurizr-SystemContext.svg"
grep -Fq 'data-qualified-name="Eventsservice"' "$diagrams/structurizr-SystemContext.svg"
grep -Fq '.Eventsservice.Eventsserver"' "$diagrams/structurizr-Containers.svg"
grep -Fq '.Eventsservice.Eventsserver.GitHubintake"' "$diagrams/structurizr-Components.svg"
