---
type: Glossary
title: Project glossary
description: Definitions of core terms used across the tbhb-dev repository.
tags: [glossary, reference]
status: draft
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Project glossary

This glossary defines core terms used across `tbhb-dev/tbhbdev`.

## Governance and roles

| Term | Definition |
| --- | --- |
| Agent | An autonomous AI session or subagent that builds, reviews, or maintains software in this repository under the constitution. |
| Constitution | The binding rules for every agent working in `tbhb-dev`, carried in short form in `AGENTS.md` and in full draft form in `docs/constitution/README.md`. |
| Decision Record | A dated record of an architectural or operational decision (`type: Decision Record` in frontmatter). |
| Law | A highest-precedence rule in section 2 of the constitution. When another rule conflicts with a Law, the Law takes precedence. |
| Operator | `@tbhb`, the human sponsor who sets direction, owns reserved decisions, and can stop any agent at any time. |
| Reviewer of record | The reviewing agent whose verdict clears the head commit of a pull request at the required review tier. |

## Repository layout

| Term | Definition |
| --- | --- |
| Factory (`factory/`) | Internal factory projects, one directory per project under `factory/`, such as `cli`, `agent-capacity`, `metrics`, `bazel-r2-cache`, and `go-vanity`. |
| Lib (`lib/`) | Shared libraries and Bazel rules (`lib/rules/`) available to both `factory/` and `products/`. |
| Ops (`ops/`) | Operational configuration, Terraform and OpenTofu (`ops/tofu/`), Ansible (`ops/ansible/`), applications, and observability (`ops/o11y/`). |
| Products (`products/`) | User-facing products, which may depend on `lib/` alone and must not depend on `factory/` internals. |
| `tbhbdev` | The public Apache-2.0 monorepo for `tbhb-dev`, built with Bazel. |

## Build, checks, and workflow

| Term | Definition |
| --- | --- |
| Affected tests | The `affected-tests` preflight stage that runs the Bazel test targets affected by changes on the current branch. |
| brief | A structured task specification (`type: Brief`) given to a build or research agent, including a hint of where to begin (`Starting points`, formerly `Touches`) and verification criteria. No check enforces the hint. |
| Frontmatter | The YAML metadata block at the top of repository Markdown files, validated against `lib/rules/docs/schemas/frontmatter.schema.json`. |
| Gazelle | The Bazel BUILD file generator checked via `bazelisk run //:gazelle` and the `gazelle` preflight stage. |
| Harness | The agent runtime environment (such as Claude Code, Codex, or Antigravity) executing a session. |
| Lint baselines | The `lint-baselines` preflight stage that checks linter baseline files against current findings. |
| Model roster | The standing table in `docs/agent-models/README.md` specifying which LLM models each kind of work uses. |
| Preflight | The repository check runner (`bazelisk run //:preflight -- --check <stage>`) supporting `affected-tests`, `gazelle`, `prose`, and `lint-baselines`. |
| Prose check | The `prose` preflight stage that validates Markdown formatting, spelling, frontmatter, and style rules. |
| Legacy PR loop | The autonomous lifecycle modeled in `docs/models/pr-loop/README.md` from issue pickup through authoring, review, CI fixes, and merge. |
| Review tier | The depth of review required by the paths a change touches, from Repository tier 0 (CI alone for eligible prose) to Tier 1 (one fresh review run) and Repository tier 2 (sensitive paths listed in `AGENTS.md`). |
| sandbox | Isolated execution environment for an agent. |
| worktree | Separate Git checkout where the agent prepares the change. |
| Trailer | A structured commit message footer (such as `Generated-by` or `Assisted-by`) validated by the commit-identity check. |

## Factory vocabulary

| Term | Definition |
| --- | --- |
| Architecture component | A package or entry point that `.go-arch-lint.yml` names and gives an explicit list of allowed imports. |
| Binary version | The version string shared by `tbhbdev-api version` and `GET /v1/version`. |
| C4 container | A separately running unit in a C4 diagram, such as the web server of the web app. |
| Command result | The exit status that `cli.Run` returns, with the output a command writes. |
| Fixture hook | A test subcommand named `hook` that the end-to-end fixture registers in the test binary and nowhere else. |
| Invocation class | The kind of a command-line invocation, decided from its first argument before any flag parsing: a subcommand to dispatch, or the root command. |
| NATS subject | A routing name formed from `events`, the provider, and the event name. |
| Provider event envelope | An event record with provider metadata, receive time, and the payload. |
| Quota probe | A command that runs a vendor tool and stores the quota data it reports in the spool. |
| Quota snapshot | One JSON file in the spool for a vendor and account alias, with the capture time and the vendor's data. |
| Quota source | An adapter that reads one kind of input and returns quota windows, such as the Claude status line or the Codex rollout files. |
| Quota window | A plan usage period of one vendor account, such as `5h` or `7d`. It has a used fraction and a reset time. |
| Repository tier 0 | The lowest review tier. It covers changes limited to prose in the wiki, drafts, research, and spikes repositories, and needs CI alone. |
| Repository tier 2 | The highest review tier. It covers sensitive paths such as those listed in `AGENTS.md`, and gets two review runs. |
| Routing projection | A subset of routing fields that the encoder uses in place of a large payload. |
| Service liveness | Whether the health endpoint of the running process returns a response. |
| Service readiness | Whether the service can accept traffic. |
| session gate | The web app component that opens the sign-in session cookie before any page renders. |
| Sign-in session | The sealed record that the auth service issues after sign-in. |
| task queue | The queue that a Temporal worker polls for tasks. |
| Temporal activity | A function that a Temporal workflow runs through Temporal, with its own timeout. |
| Temporal namespace | The Temporal partition that holds the workflows. |
| Temporal workflow | A function whose steps Temporal records and can replay. |
| Test wrapper | The `tbhbdev-next-e2e` test binary, which registers the fixture hook and passes the process arguments and streams to `cli.Run`. |
| Webhook delivery | One provider webhook request with its webhook delivery identifier. |
