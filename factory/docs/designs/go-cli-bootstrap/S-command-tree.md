---
type: Design Appendix
title: Command tree
description: Map the public Python dispatch paths to Go leaves.
tags: [cli, go, design]
status: draft
parent: README.md
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:5791e98cf8338ef1
    at: "2026-12-07T13:33:40Z"
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Command tree

[Design overview](README.md)

<!-- cspell:words sendmessage -->

The paths below omit the executable. Use checkout `ec917d3c48cf` for the Python paths. Start with the union of `cli.TOOLS` and `command.COMMANDS`, then follow `add_subparsers`, `add_parser`, parser aliases, loops, positional action choices and `argv` dispatch in `factory/cli/src/tbhbdev`. The later checkout at `ec917d3c4` also has these paths. Python registers **43 distinct root names**. The decision's help snapshot counted 44. Root flags are separate. Both root help spellings remain available, and `-V` is the short spelling of `--version`.

## Agent, host, and hook paths

| Python | Go |
| --- | --- |
| `agent` | `agent config check` |
| `agent exec` | `agent run` |
| `agent wait` | `run wait` |
| `agent status` | `run view` |
| `agent kill` | `run stop` |
| `agent clean` | `run clean` |
| `agent keep` | `run keep` |
| `agent log` | `run log view` |
| `agent diff` | `run diff view` |
| `agent send` | `run send` |
| `agent heal` | `host version repair` |
| `agent launch` | `bundle launch` |
| `agent run` | `bundle run` |
| `agent run-host` | `host run` |
| `agent send-host` | `host message send` |
| `agent ssh-serve` | `ssh serve` |
| `agent ssh-serve run-host` | `ssh run` |
| `agent ssh-serve preflight` | `ssh check` |
| `agent ssh-serve result` | `ssh result view` |
| `agent ssh-serve kill` | `ssh stop` |
| `agent check-slot` | `slot check` |
| `agent admitted` | `slot count` |
| `agent sweep` | `run sweep` |
| `agent-env` | `harness run` |
| `agy record` | `session record` |
| `agy export` | `session export` |
| `host check` | `host check` |
| `host repair` | `host repair` |
| `version-check` | `host version check` |
| `brief new` | `brief create` |
| `brief check` | `brief check` |
| `session-archive fetch` | `session archive fetch` |
| `guard-gh-pr` | `guard gh-pr run` |
| `guard-op` | `guard op run` |
| `state-guard` | `guard state run` |
| `guard-gh-poll` | `guard gh-poll run` |
| `guard-gh-config-dir` | `guard gh-config-dir run` |
| `guard-sendmessage-clock` | `guard sendmessage-clock run` |
| `guard-ops-no-lazy-stop` | `guard stop run` |
| `guard-scripts` | `guard script run` |
| `guard-agent-model` | `guard agent-model run` |
| `session-context` | `hook session-context run` |
| `pre-push-guard` | `guard pre-push run` |
| `run-stop-hook` | `hook run-stop run` |
| `tool-call` | `hook tool-call run` |
| `pr hook` | `hook pr run` |
| `identity record` | `hook identity run` |
| `install --hook` | `hook session-start run` |
| `identity trailer` | `identity trailer edit` |
| `identity consume` | `identity claim consume` |
| `identity check` | `identity check` |
| `identity stamp-docs` | `document stamp` |
| `verify-range` | `identity range check` |

Before switching entry points, migrate callers of Python `agent run` to `bundle run`. The proposed Go `agent run` executes a different operation. Check both callers in the migration fixture.

Continue with [paths and caller details for the remaining commands](S-issue-review-and-repository-commands.md). [Command vocabulary and cached tree check](S-command-vocabulary.md) · [Port owners](I-port-map.md)
