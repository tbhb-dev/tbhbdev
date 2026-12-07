---
type: Design Appendix
title: Port map
description: Map the Python entry points and their supporting packages to Go by caller contract.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Port map

[Design overview](README.md)

<!-- cspell:words sendmessage -->

For every reachable Python entry at `ec917d3c48cf`, see its Go path in the [command tree](S-command-tree.md). Consult the [vocabulary](S-command-vocabulary.md) for depth and accepted words. Python registers 43 root names. For the earlier inventory, the survey at `e8a55449e` gives the port's registration, parser counts, runtime counts, package paths, and evidence paths. Refresh each port's source and compatibility fixtures when it starts. Port the first CUE-backed command with the helper binary as a separate release asset. Measure its startup time.

## Package layout for ports

Each row groups public names by the code they need. Paths in the source column are under `factory/cli/src/tbhbdev` at the inventory revision. Place a result command in `internal/cmd` and call the package listed under `internal/domain`. For a hook, the adapter decodes its harness protocol. A wrapper preserves the remaining arguments for its child process and streams. Namespaces may contain classes. [Exit contracts](C-output-and-errors.md)

| Python names (Go spellings in the command tree) | Source | Class and Go destination |
| --- | --- | --- |
| `adr`, `escalate`, `issue` | `adr.py`, `escalate.py`, `issue.py`, `content/` | Result leaves over `domain/issue` and document operations. Move content parsing and relationships below the leaf. Keep list, local and live read, and check schemas, edit conflicts and stale-note status. |
| `admin`, `secret`, `gh-app`, `repo` | `admin/command.py`, `secret.py`, `gh_app/command.py`, `repo/bootstrap.py` | Result leaves over `domain/admin`, `secret`, `credential` and `repo`. Preserve raw secret output, scoped writes, and durable audits. |
| `agent`, `host`, `brief`, `session-archive`, `cue` | `agent/command.py`, `host/command.py`, `build_launch/brief.py`, `session_archive/fetch.py`, `cue_runtime.py` | Result leaves over `domain/agent`, `host`, `brief`, `archive` and `tools`. Turn parser namespaces into requests before admission, host selection, or launch. |
| `factory` | `cli.py`, `loop_conform/command.py`, `self_improve/command.py` | Result leaves for loop conform and self-improve. Put loop rules in `domain/loop/<loop>`, record typed events, preserve ordering of required logs, and state writes. |
| `pr`, `run`, `review`, `merge`, `merge-queue-remove` | `pull_request/{command,close,rerun}.py`, `review/review_policy.py`, `merge/{command,remove}.py` | Result and policy leaves over `domain/pr`, `review` and `merge`. Preserve the `pr close` guard path and an exit status from a child process that performs a merge write. Dispatch `pr hook` with its hook protocol. |
| `bazel`, `monorepo`, `worktree-sweep`, `version-check`, `install`, `verify-range`, `identity` | `bazel/command.py`, `monorepo/`, `install/`, `identity/dispatcher.py` | Result leaves over `domain/build`, `workspace`, `install` and `identity`. Preserve fixed build-summary JSON, sweep bytes and version-check arrays. `install --hook` and `identity record` select hook behavior. |
| `guard-gh-pr`, `guard-op`, `state-guard`, `guard-gh-poll`, `guard-gh-config-dir`, `guard-sendmessage-clock`, `guard-ops-no-lazy-stop`, `guard-scripts`, `guard-agent-model`, `session-context` | `command.py`, `guard/`, `agent/session_context.py` | Ten argv-free entries over `domain/guard` or `agent`. Decode stdin only for protocols that supply it. Session context can produce empty output and succeed. |
| `pre-push-guard`, `run-stop-hook`, `tool-call` | `guard/pre_push_guard.py`, `agent/run_stop_hook.py`, `run_telemetry/tool_calls.py` | Hook adapters for Git remote/URL plus ref lines, stop decisions and tool-call telemetry. Preserve the Git hook's refusal status 1. |
| `gh-shim`, `agent-env`, `bazel-wrapper`, `agy record` | `gh_app/shim.py`, `bazel/wrapper.py`, `agy.py` | Wrappers over `domain/quota`, `agent`, `build` and the process runner. Parse only wrapper-owned arguments. `agy export` is a result operation. |
| `analytics` | `analytics/command.py`, `analytics/database.py` | Go defines the command contract and configuration. Delegate the analytics workload to its Python owner while it needs that stack. |

For packages without root names, `read` supplies domain-owned GitHub reads, `pinned_tools` and `scan_config` supply tool and config adapters, and `run_end` feeds loop decisions. Move `support/process.py` to the process boundary. Keep schemas and fixtures as data. The survey measured 17 modules passing whole namespaces, 69 writing stdout, and 76 writing stderr. Use those sites to find hidden caller contracts before each switch. Runtime evidence

## Python stays for

- Analytics database and data-processing work that benefits from the Python stack.
- Data-science work such as exploratory analysis and models.

In-flight issue commands and the bootstrap quota and install bridges have explicit handoffs. they're temporary dependencies. Scope decision
