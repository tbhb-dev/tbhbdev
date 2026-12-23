---
description: Rerunning the failed jobs of a workflow run and canceling a CI run.
generated:
  - role: generated
    harness: claude-code:2.1.346
    model: anthropic:claude-sonnet-5-6
    effort: high
    surface: sdk-cli
    session: sha-256-64:7557be11c6548ab0
    at: "2026-12-23T20:20:00Z"
status: stable
tags: [agent-tools]
title: Workflow run commands
type: Reference
---

# Workflow run commands

`run` acts on one workflow run of the repository that `gh` resolves for the working directory, or that `GH_REPO` names.

## Rerun

`run rerun RUN_ID --failed` reruns the failed jobs of the run.

## Cancel

`run cancel RUN_ID --reason TEXT` cancels a CI run of `tbhb-dev/afakt` or `tbhb-dev/tbhbdev`. Reading comes first. Before stopping anything, the command prints the repository, workflow, branch, and event of the run that the cancel would end, so that a wrong run ID shows up in its output. A successful call ends with one line for a log: time, run, head commit, outcome, and reason. Has the run ended already? That counts as done, with exit status 0.

It cancels only these workflows, so that it never stops one that releases, publishes or deploys:

| Repository | Workflow file | Events |
| --- | --- | --- |
| `tbhb-dev/afakt` | `ci.yml`, `vz.yml`, `previews-build.yml`, `mac-cache.yml` | any |
| `tbhb-dev/tbhbdev` | `ci.yml` | `pull_request`, `merge_group` |
| `tbhb-dev/tbhbdev` | `linux-cache-fill.yml`, `macos-cache-fill.yml` | any |

The caller needs an agent session, or a run hash. It refuses a managed agent run, which has `TBHBDEV_AGENT_RUN` or `TBHBDEV_RUN_NAME` set, and a caller with neither a session nor a run.
