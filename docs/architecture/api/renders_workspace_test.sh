#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

runfiles=${RUNFILES_DIR:-${TEST_SRCDIR:?}}
diagrams=$runfiles/$1/diagrams
grep -Fq 'data-qualified-name="Contributor"' "$diagrams/structurizr-SystemContext.svg"
grep -Fq 'data-qualified-name="FactoryAPI"' "$diagrams/structurizr-SystemContext.svg"
grep -Fq '.FactoryAPI.APIserver"' "$diagrams/structurizr-Containers.svg"
grep -Fq '.FactoryAPI.APIserver.HTTPadapter"' "$diagrams/structurizr-Components.svg"
grep -Fq '.FactoryAPI.APIserver.Generatedrouter"' "$diagrams/structurizr-Components.svg"
