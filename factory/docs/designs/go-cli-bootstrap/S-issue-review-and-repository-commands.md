---
type: Design Appendix
title: Issue, review, and repository commands
description: Continue the parser-source mapping for issue work, tools and repository operations.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Issue, review, and repository commands

[Design overview](README.md)

Paths omit the executable. [Source revision, agent commands, hooks, and guards](S-command-tree.md)

## Issue, pull request, and review paths

| Python                    | Go                      |
| ------------------------- | ----------------------- |
| `issue list`              | `issue list`            |
| `issue show`              | `issue view`            |
| `issue view`              | `issue view`            |
| `issue update`            | `issue edit`            |
| `issue comment`           | `issue comment`         |
| `issue reopen`            | `issue reopen`          |
| `issue close`             | `issue close`           |
| `issue create`            | `issue create`          |
| `issue link`              | `issue relation edit`   |
| `issue link-sub`          | `issue relation edit`   |
| `issue unlink-sub`        | `issue relation edit`   |
| `issue block`             | `issue relation edit`   |
| `issue unblock`           | `issue relation edit`   |
| `issue lint`              | `issue draft check`     |
| `issue check`             | `issue check`           |
| `issue import`            | `issue import check`    |
| `issue ids check`         | `issue id check`        |
| `issue relations-audit`   | `issue relation check`  |
| `issue move-touches`      | `issue scope move`      |
| `issue record-audit`      | `issue record check`    |
| `adr new`                 | `adr create`            |
| `escalate`                | `escalation create`     |
| `pr ready`                | `pr mark-ready`         |
| `pr rebase`               | `pr rebase`             |
| `pr rerun`                | `pr check rerun`        |
| `pr triage`               | `pr check triage`       |
| `pr retitle`              | `pr title edit`         |
| `pr delete-branch`        | `pr branch delete`      |
| `pr delete-orphan-branch` | `branch delete`         |
| `pr reopen`               | `pr reopen`             |
| `pr checks`               | `pr check list`         |
| `pr close`                | `pr close`              |
| `pr check`                | `pr draft check`        |
| `pr create`               | `pr create`             |
| `pr edit`                 | `pr edit`               |
| `run rerun`               | `workflow run rerun`    |
| `merge`                   | `pr merge`              |
| `merge-queue-remove`      | `pr queue remove`       |
| `review draft`            | `review draft create`   |
| `review check`            | `review check`          |
| `review policy check`     | `review policy check`   |
| `review post`             | `review post`           |
| `review dismiss`          | `review dismiss`        |
| `review reply`            | `review reply`          |
| `review threads`          | `review thread list`    |
| `review resolve`          | `review thread resolve` |
| `review unresolve`        | `review thread reopen`  |

## Configuration, tools, and repository paths

| Python                      | Go                         |
| --------------------------- | -------------------------- |
| `admin call`                | `admin request run`        |
| `admin secret-repos add`    | `secret repo add`          |
| `secret read`               | `secret field read`        |
| `secret get`                | `secret view`              |
| `secret list`               | `secret list`              |
| `secret create`             | `secret create`            |
| `secret edit`               | `secret edit`              |
| `secret delete`             | `secret delete`            |
| `secret move`               | `secret move`              |
| `gh-app`                    | `app token create`         |
| `gh-app --cooldown-until`   | `app cooldown edit`        |
| `gh-app --cooldown-status`  | `app cooldown view`        |
| `gh-shim`                   | `gh run`                   |
| `analytics migrate`         | `analytics migrate`        |
| `analytics contract check`  | `analytics contract check` |
| `bazel`                     | `build summary view`       |
| `bazel-wrapper`             | `bazel run`                |
| `cue path`                  | `cue path view`            |
| `factory loop conform`      | `loop check`               |
| `factory loop self-improve` | `loop improve`             |
| `install`                   | `hook install`             |
| `install cli`               | `cli install`              |
| `monorepo map`              | `monorepo map`             |
| `monorepo import`           | `monorepo import`          |
| `monorepo verify`           | `monorepo check`           |
| `repo bootstrap`            | `repo configure`           |
| `worktree-sweep`            | `worktree sweep`           |
| `--version`                 | `version view`             |

## Caller details

Issue 14 adds `quota-protocol` to Python after this inventory. Retire that capability probe with the quota bridge.

- `agent/command.py` checks settings on bare invocation. The driver parser registers the lifecycle verbs in a loop. The bundle verifies the executable and scan digests. The host dispatcher accepts the request directly. `agent/ssh_serve.py` accepts a forced SSH command or explicit words. Keep its old wire grammar at the transport boundary.
- `issue.py` prepends the implicit issue kind for the close parser. Its helper's internal `issue issue` and `issue pr` prefixes never enter the public tree. Preserve local versus live reads through the source selector on `issue view`. For `issue relation edit`, map each legacy action to relation kind, direction and add/remove. Keep its operand order and dry-run behavior in compatibility fixtures.
- `pull_request/arguments.py` registers `pr close` for discovery. The dispatcher sends it through the guarded close handler. Keep PR check reruns by PR distinct from workflow reruns by run ID. A PR branch deletion and an orphan branch deletion have different preconditions.
- `review/review.py` delegates policy before parsing the other verbs. `secret.py` aliases `add_parser` to `command`. `admin/command.py` and `host/command.py` use positional action choices. Harness names, OS choices, and child arguments are operands.
- Keep the former hook and guard spellings in Python until each caller switches. Bind the same stdin, streams, and statuses at the Go leaf. Preserve compatibility at command metadata, appears in help and produces a warning on use, on a protocol-permitted stream. [Output](C-output-and-errors.md)

[Command vocabulary and cached tree check](S-command-vocabulary.md) · [Port owners](I-port-map.md)
