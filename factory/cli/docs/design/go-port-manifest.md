---
type: Design Draft
title: Go port manifest
description: Each retained Python command by migration wave, the binary test or issue that covers its Go port, and the scope, prerequisites and caller of each gap.
tags: [design, go, python, port]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-14T00:00:00Z"
---

# Go port manifest

## Summary

This manifest lists every command the Python `tbhbdev` tool serves, grouped by migration wave, with the evidence that its Go port exists. A command is delivered only when the built `tbhbdev-next` binary runs it and a binary test covers it. A Go package that no binary registers is not delivered. The strategy of the port is in [Solution strategy](../../../../docs/architecture/cli/04-solution-strategy.md).

The approved command tree is not in this repository. The waves and the command list below come from the Python command table in `factory/cli/src/tbhbdev/cli.py` and `command.py` and from the Go packages under `factory/cli/internal/cmd`. Compare each row with the approved tree before building a gap, and correct the wave here when they differ.

## Delivered state

On the current build, `tbhbdev-next --help` lists `version`, `completion` and `help`. `guard memory <harness>` is dispatched before the root command parses arguments, so help does not list it. `issue`, `pr` and `review` return `unknown command`. `merge` and `release` are not registered in `tbhbdev-next` either. The `release draft` command runs only in the separate CI release binary `tbhbdev-next-release-ci`.

## Waves

Status values: `delivered` has a binary test, `package` has Go code and package tests but no registration in `tbhbdev-next`, and `gap` has neither. A registered command with no binary script is also a `gap`.

### Wave 0: root and dispatch

| Command | Status | Evidence |
| --- | --- | --- |
| `version view` | delivered | `factory/cli/internal/e2e/testdata/root.txtar` and `stamped.txtar` run the binary. |
| `--version`, `-V`, `--help` | delivered | `root.txtar` and `stamped.txtar`. |
| `guard memory <harness>` | gap | Registered in `cli.Commands()` and covered by `TestGuardMemoryIsRegistered` in `factory/cli/internal/cli`. No binary script runs it, and the Python `guard-*` hooks are separate commands. |

### Wave 1: checked GitHub writes

| Command | Status | Evidence |
| --- | --- | --- |
| `issue create`, `edit`, `comment` | package | `factory/cli/internal/cmd/issue` tests. The built binary rejects `issue`. |
| `issue check` | package | `factory/cli/internal/cmd/issue/check_test.go`. |
| `pr create`, `edit`, `title` | package | `factory/cli/internal/cmd/pr` tests. |
| `review reply`, `dismiss` | package | `factory/cli/internal/cmd/review` tests. |
| `merge message` | package | `factory/cli/internal/cmd/merge` tests. |
| `release draft` | package | `factory/cli/internal/cmd/releasehttps` tests. Runs in `tbhbdev-next-release-ci` only. |

### Wave 2: hooks and guards

| Command | Status |
| --- | --- |
| `guard-gh-pr`, `guard-op`, `guard-gh-poll`, `guard-gh-config-dir`, `guard-scripts`, `guard-agent-model`, `state-guard`, `pre-push-guard` | gap |
| `session-context`, `run-stop-hook` | gap |
| `identity`, `verify-range` | gap |

### Wave 3: agent and host operation

| Command | Status |
| --- | --- |
| `agent`, `brief`, `host`, `install`, `version-check`, `host-version-repair` (Python: `host version repair`) | gap |
| `gh-shim`, `agent-env`, `quota-protocol`, `gh-app` | gap |
| `monorepo`, `worktree-sweep`, `repo`, `run`, `merge-queue-remove` | gap |

### Wave 4: remaining tools

| Command | Status |
| --- | --- |
| `admin`, `secret`, `session-archive`, `tool-call`, `cue`, `bazel-wrapper` | gap |

## Gaps

Every gap is one build: a command or a group that shares one Python module, with its tests. The prerequisite for every gap is the dispatch registration in `cli.Commands()` or the root command, and a binary script under `factory/cli/internal/e2e/testdata` that runs it.

| Slice | Scope of one build | Prerequisites | Caller or owner needed for cutover |
| --- | --- | --- | --- |
| Wave 0 `guard memory` | Add the binary script for each of `claude`, `codex` and `antigravity`. | None. | The harness hook configuration written by `tbhbdev install`. |
| Wave 1 registration | Register one of `issue`, `pr`, `review`, `merge message` in the binary per build, with its binary script. | The Go package already exists. The command needs the GitHub client and repository reader contract in [GitHub read commands](gh-read-commands.md). | The agent and the pull request tooling that call `tbhbdev pr` and `tbhbdev issue` today. |
| Wave 1 `release draft` | Register in `tbhbdev-next` or keep the CI binary as the retained form, and record which. | Decision on the retained form. | The CI release job. |
| Wave 2 guards | One guard per build, each with a hook-payload script like `hook.txtar`. | `hookio` support for the harness payload, and Wave 0 `guard memory` delivered first. | The harness hook entry for that guard. |
| Wave 2 `identity`, `verify-range` | One command per build. | Commit trailer rules ported to a domain package. | The Git hooks and CI that call them. |
| Wave 3 agent and host | One command per build. | The Python state directory and config readers have Go equivalents. `gh-shim`, `agent-env` and `quota-protocol` also retire the quota bridge in [Risks and technical debt](../../../../docs/architecture/cli/11-risks-and-technical-debt.md). | The operator for `host` and `install`, and the harness for `agent` and `brief`. |
| Wave 4 tools | One tool per build. | The configuration loader and secret access from `factory/cli/internal`. | The operator or CI job that runs the tool. |

Name the caller owner in the build issue for each slice before starting it. This manifest cannot name them, because the callers are configured outside this repository's code for most commands.

## Evidence for cutover and retirement

Cut a caller over to `tbhbdev-next` for a command only when all of these hold, and record each in the pull request that changes the caller:

- A binary script in `factory/cli/internal/e2e/testdata` runs the command through the built binary and compares stdout, stderr and exit status with the Python command on the same input.
- The command appears in `tbhbdev-next --help`, or its dispatch entry is in `cli.Commands()` for a hook or raw-argument command.
- Every caller listed for the command in the table above now invokes `tbhbdev-next`, found with a search of the repository and the harness hook configuration.
- The Python command's own tests still pass until retirement, so a rollback is one caller change.

Retire a Python command in a separate change after cutover when:

- No caller in the repository or in an installed hook configuration invokes the Python name.
- The Go command has run in place of it for the soak period the coordinator sets, with no rollback.
- The change removes the entry from the command table and the module and its tests together.

Retire the Python `tbhbdev` package when its command table is empty.
