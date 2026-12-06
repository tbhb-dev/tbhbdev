---
issue_id: 01a24970-054a-7370-93ad-ddfcdd542567
type: Defect
title: "Renovate mise lock ignores the npm package manager setting"
labels: [area/lib]
parent: none
parent_slug: epic-ci-checks-stay-reliable
target: tbhb-dev/tbhbdev
parent_target: tbhb-dev/tbhbdev
blocked_by: []
origin: [pr-831-review-launch-fault]
priority: Expedite
work_type: Unplanned
source: Triage
number:
destination: tbhbdev/.github/workflows
status: Draft
generated:
  - role: generated
    harness: claude-code:2.1.333
    model: anthropic:claude-sonnet-5-5
    surface: cli
    at: "2026-12-06T04:00:00Z"
not_ready: cue metadata.fields.source 5 errors in empty disjunction
mech: returned
---

## Outcome

A Renovate bump of an npm tool writes a `mise.lock` that `mise install` accepts.

## Context

Renovate runs `mise lock` with `MISE_SAFE=1`. Safe mode ignores `npm.package_manager = "npm"` in `mise.toml`. The `cspell` 10.6.0 lock in tbhbdev#831 got an `aube` entry and `.mise/locks/cspell/10.6.0/`, and `mise install` failed. On mise 2026.11.12, `MISE_NPM_PACKAGE_MANAGER=npm` prevented both.

Touches: `.github/workflows/renovate.yaml` `mise.lock`

## Actual

The Renovate lock update for an npm tool adds an `aube` dependency graph to `mise.lock` and sidecar files under `.mise/locks/`.

## Reproduction

1. Set `cspell` to 10.6.0 in `mise.toml`.
2. Run `MISE_SAFE=1 mise lock --platform linux-x64,linux-arm64,macos-arm64 cspell`.
3. Search `mise.lock` for `aube`.

## Acceptance criteria

- AC1: `renovate.yaml` sets `RENOVATE_CUSTOM_ENV_VARIABLES` to `{"MISE_NPM_PACKAGE_MANAGER":"npm"}`.
- AC2: A CI check fails when `mise.lock` contains `aube` or `.mise/locks/` contains a file.

## Verification

- V1: Regression test: with the setting, `MISE_SAFE=1 mise lock` on a bumped `cspell` pin doesn't leave `aube` entries.
- V2: Regression test: the CI check fails on a lock fixture containing `aube` and passes on main's lock.

## Out of scope

- Changing the safe-mode setting.
- Regenerating the lock of tbhbdev#831.
