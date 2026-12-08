---
type: Standard
id: shell
practice: software-development
title: Shell standard
description: Where shell fits, strict mode, linting, portability, and operator scripts.
status: active
owner: tools
updated: "2026-12-08"
---

# Shell standard

<!-- cspell:words shfmt shellcheck pipefail -->

## Purpose

Use this standard to keep shell scripts short, strict, linted, and portable.
Stable rule IDs (`shell-NNN`) let reviews, build briefs, and checks cite the same obligation as wording evolves.

## Scope

This standard applies to every shell script in this repository: files named `*.sh` or `*.sh.tpl`, and files with a `sh` or `bash` shebang. It covers build helpers, test scripts, hooks, and operator scripts.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `shell-001` | `should` | Use shell only to start a program, set up its environment, or chain a few commands. Write a script that parses data, keeps state, or needs more than one screen of branching in Python or Go. | Shell has no types, tests, or structured errors, so logic grows costly to review and to change. | Pull request review |
| `shell-002` | `must` | Start a Bash script with `#!/usr/bin/env bash` and `set -euo pipefail`. Start a POSIX script with `#!/bin/sh` and `set -eu`. | Failing on an error, an unset variable, or a broken pipe stops a script before it acts on bad input. | Pull request review |
| `shell-003` | `must` | Pass `shellcheck` with `-o check-extra-masked-returns`, and explain each `shellcheck disable` comment. | Static analysis catches quoting, masked exit status, and portability defects before review. | `@tbhb_rules//lint:shellcheck_test` (the root `shellcheck_test`) |
| `shell-004` | `must` | Format scripts with `shfmt` using the style in `.editorconfig` (two-space indent, Bash variant). | One layout keeps diffs free of style noise. | `@tbhb_rules//lint:shfmt_test` (the root `shfmt_test`) |
| `shell-005` | `must` | Create temporary files and directories with `mktemp` and a `${TMPDIR:-/tmp}` template, and remove them with a `trap`. | Unique names in the caller's temporary directory avoid clashes and leftovers across concurrent runs. | `@tbhb_rules//repo/tests:mktemp_test` (bare `mktemp`) and Pull request review (`trap` cleanup) |
| `shell-006` | `must` | Use only options that both GNU and BSD tools accept, or only Bash builtins, in a script that runs on Linux and macOS. | Hermetic checks and developer machines run the same script on both systems. | Pull request review |
| `shell-007` | `must` | Read an operator script's inputs from arguments, check them with `${1:?message}` or a usage message, and exit nonzero on bad input. | An operator sees at once what a script needs, and a caller never mistakes a failed start for success. | Pull request review |
| `shell-008` | `should` | Make an operator script that changes a host safe to run twice, and print each change it makes. | A rerun after a partial failure repairs the host, and the operator can see what changed. | Pull request review |

## How it's checked

The root `shellcheck_test` and `shfmt_test` targets find scripts by name and by shebang, so a new script is checked without a change to the build. They skip only the scripts that the matching pre-commit hook skips.
`//lib/rules/repo/tests:mktemp_test` rejects a bare `mktemp` in tracked scripts and templates. Reviewers check the rest against this page: where shell fits, strict mode, `trap` cleanup, portability, and the behavior of operator scripts.

## Exceptions

`shell-002` has these exceptions:

- `ops/ansible/roles/deploy_runner/files/job-guard.sh` must run the same under `sh` and under `bash -e -o pipefail`, so it checks each command that can fail in an `if` or after `||`.
- `ops/ansible/roles/actions_runner_pool/files/actions-runner-slot-lib.sh` runs nothing on its own. The two phase scripts that source it own the strict mode.
- `ops/ansible/roles/actions_runner_pool/files/actions-runner-slot-stop.sh` sets `-uo pipefail` without `-e`, because cleanup must continue past a failed step.
- `factory/release_status.sh` (a POSIX script that runs three commands) and the stand-in subjects under `lib/rules/testing/tests/` and `lib/rules/lint/tests/` run one command or print one message, and `exit` carries their status.
- `lib/rules/apple/e2e/smoke/tools/swift_format_unavailable.sh` prints one message and fails on purpose.
- `.github/prose-lint.sh` sets `-eo pipefail` and stays without `-u` until its optional arguments are guarded.
- `lib/rules/repo/baseline/files/.github/gitleaks-hook.sh` and `worktree-env-hook.sh` stay without strict mode until their `||` handling is reviewed.

`shell-003` and `shell-004` skip `.github/actions/affected-targets/select.sh`, and `shell-004` also skips `factory/cli/combine_coverage.sh`. Both skips match the pre-commit hooks.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Repository instructions](../../AGENTS.md)
