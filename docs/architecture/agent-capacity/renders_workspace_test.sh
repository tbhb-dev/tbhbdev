#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

set -euo pipefail

runfiles=${RUNFILES_DIR:-${TEST_SRCDIR:?}}
diagrams=$runfiles/$1/diagrams
grep -Fq 'Contributor' "$diagrams/structurizr-Context.svg"
grep -Fq 'collector' "$diagrams/structurizr-Context.svg"
grep -Fq 'internal/cli' "$diagrams/structurizr-Components.svg"
grep -Fq 'internal/export' "$diagrams/structurizr-Components.svg"
