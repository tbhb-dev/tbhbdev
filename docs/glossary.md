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
| Brief | A structured task specification (`type: Brief`) given to a build or research agent, including a hint of where to begin (`Starting points`, formerly `Touches`) and verification criteria. No check enforces the hint. |
| Frontmatter | The YAML metadata block at the top of repository Markdown files, validated against `lib/rules/docs/schemas/frontmatter.schema.json`. |
| Gazelle | The Bazel BUILD file generator checked via `bazelisk run //:gazelle` and the `gazelle` preflight stage. |
| Harness | The agent runtime environment (such as Claude Code, Codex, or Antigravity) executing a session. |
| Lint baselines | The `lint-baselines` preflight stage that checks linter baseline files against current findings. |
| Model roster | The standing table in `docs/agent-models/README.md` specifying which LLM models each kind of work uses. |
| Preflight | The repository check runner (`bazelisk run //:preflight -- --check <stage>`) supporting `affected-tests`, `gazelle`, `prose`, and `lint-baselines`. |
| Prose check | The `prose` preflight stage that validates Markdown formatting, spelling, frontmatter, and style rules. |
| Pull request loop | The autonomous lifecycle modeled in `docs/models/pr-loop/README.md` from issue pickup through authoring, review, CI fixes, and merge. |
| Review tier | The depth of review required by the paths a change touches, from Tier 0 (CI alone for eligible prose) to Tier 1 (one fresh review run) and Tier 2 (sensitive paths listed in `AGENTS.md`). |
| Sandbox / worktree | An isolated Git worktree and execution environment where an agent develops and tests a change before pushing an `agent/` branch. |
| Trailer | A structured commit message footer (such as `Generated-by` or `Assisted-by`) validated by the commit-identity check. |
