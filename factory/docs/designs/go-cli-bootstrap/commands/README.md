---
type: Design Appendix
title: Command reference index
description: Index and manual page template for proposed tbhbdev-next commands.
tags: [cli, go, design]
status: draft
parent: ../README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->
<!-- cspell:words sendmessage -->

# Command reference index

[Design overview](../README.md) · [Command tree](../S-command-tree.md) · [Command vocabulary](../S-command-vocabulary.md)

Every proposed `tbhbdev-next` command gets a manual page in this directory. Status for every command below is `proposed`. Group roots link to their pages in this directory, and leaf pages show their planned target filenames.

## Index

### Root

- [`tbhbdev-next`](tbhbdev-next.md): status proposed

### `admin`

- [`admin`](admin.md): status proposed
- `admin request run` (`admin-request-run.md`): status proposed

### `adr`

- [`adr`](adr.md): status proposed
- `adr create` (`adr-create.md`): status proposed

### `agent`

- [`agent`](agent.md): status proposed
- `agent config check` (`agent-config-check.md`): status proposed
- `agent run` (`agent-run.md`): status proposed

### `analytics`

- [`analytics`](analytics.md): status proposed
- `analytics contract check` (`analytics-contract-check.md`): status proposed
- `analytics migrate` (`analytics-migrate.md`): status proposed

### `app`

- [`app`](app.md): status proposed
- `app cooldown edit` (`app-cooldown-edit.md`): status proposed
- `app cooldown view` (`app-cooldown-view.md`): status proposed
- `app token create` (`app-token-create.md`): status proposed

### `bazel`

- [`bazel`](bazel.md): status proposed
- `bazel run` (`bazel-run.md`): status proposed

### `branch`

- [`branch`](branch.md): status proposed
- `branch delete` (`branch-delete.md`): status proposed

### `brief`

- [`brief`](brief.md): status proposed
- `brief check` (`brief-check.md`): status proposed
- `brief create` (`brief-create.md`): status proposed

### `build`

- [`build`](build.md): status proposed
- `build summary view` (`build-summary-view.md`): status proposed

### `bundle`

- [`bundle`](bundle.md): status proposed
- `bundle launch` (`bundle-launch.md`): status proposed
- `bundle run` (`bundle-run.md`): status proposed

### `cli`

- [`cli`](cli.md): status proposed
- `cli install` (`cli-install.md`): status proposed

### `config`

- [`config`](config.md): status proposed
- `config check` (`config-check.md`): status proposed
- `config show` (`config-show.md`): status proposed

### `cue`

- [`cue`](cue.md): status proposed
- `cue path view` (`cue-path-view.md`): status proposed

### `document`

- [`document`](document.md): status proposed
- `document stamp` (`document-stamp.md`): status proposed

### `escalation`

- [`escalation`](escalation.md): status proposed
- `escalation create` (`escalation-create.md`): status proposed

### `gh`

- [`gh`](gh.md): status proposed
- `gh run` (`gh-run.md`): status proposed

### `guard`

- [`guard`](guard.md): status proposed
- `guard agent-model run` (`guard-agent-model-run.md`): status proposed
- `guard gh-config-dir run` (`guard-gh-config-dir-run.md`): status proposed
- `guard gh-poll run` (`guard-gh-poll-run.md`): status proposed
- `guard gh-pr run` (`guard-gh-pr-run.md`): status proposed
- `guard op run` (`guard-op-run.md`): status proposed
- `guard pre-push run` (`guard-pre-push-run.md`): status proposed
- `guard script run` (`guard-script-run.md`): status proposed
- `guard sendmessage-clock run` (`guard-sendmessage-clock-run.md`): status proposed
- `guard state run` (`guard-state-run.md`): status proposed
- `guard stop run` (`guard-stop-run.md`): status proposed

### `harness`

- [`harness`](harness.md): status proposed
- `harness run` (`harness-run.md`): status proposed

### `hook`

- [`hook`](hook.md): status proposed
- `hook identity run` (`hook-identity-run.md`): status proposed
- `hook install` (`hook-install.md`): status proposed
- `hook pr run` (`hook-pr-run.md`): status proposed
- `hook run-stop run` (`hook-run-stop-run.md`): status proposed
- `hook session-context run` (`hook-session-context-run.md`): status proposed
- `hook session-start run` (`hook-session-start-run.md`): status proposed
- `hook tool-call run` (`hook-tool-call-run.md`): status proposed

### `host`

- [`host`](host.md): status proposed
- `host check` (`host-check.md`): status proposed
- `host message send` (`host-message-send.md`): status proposed
- `host repair` (`host-repair.md`): status proposed
- `host run` (`host-run.md`): status proposed
- `host version check` (`host-version-check.md`): status proposed
- `host version repair` (`host-version-repair.md`): status proposed

### `identity`

- [`identity`](identity.md): status proposed
- `identity check` (`identity-check.md`): status proposed
- `identity claim consume` (`identity-claim-consume.md`): status proposed
- `identity range check` (`identity-range-check.md`): status proposed
- `identity trailer edit` (`identity-trailer-edit.md`): status proposed

### `issue`

- [`issue`](issue.md): status proposed
- `issue check` (`issue-check.md`): status proposed
- `issue close` (`issue-close.md`): status proposed
- `issue comment` (`issue-comment.md`): status proposed
- `issue create` (`issue-create.md`): status proposed
- `issue draft check` (`issue-draft-check.md`): status proposed
- `issue edit` (`issue-edit.md`): status proposed
- `issue id check` (`issue-id-check.md`): status proposed
- `issue import check` (`issue-import-check.md`): status proposed
- `issue list` (`issue-list.md`): status proposed
- `issue record check` (`issue-record-check.md`): status proposed
- `issue relation check` (`issue-relation-check.md`): status proposed
- `issue relation edit` (`issue-relation-edit.md`): status proposed
- `issue reopen` (`issue-reopen.md`): status proposed
- `issue scope move` (`issue-scope-move.md`): status proposed
- `issue view` (`issue-view.md`): status proposed

### `loop`

- [`loop`](loop.md): status proposed
- `loop check` (`loop-check.md`): status proposed
- `loop improve` (`loop-improve.md`): status proposed

### `monorepo`

- [`monorepo`](monorepo.md): status proposed
- `monorepo check` (`monorepo-check.md`): status proposed
- `monorepo import` (`monorepo-import.md`): status proposed
- `monorepo map` (`monorepo-map.md`): status proposed

### `pr`

- [`pr`](pr.md): status proposed
- `pr branch delete` (`pr-branch-delete.md`): status proposed
- `pr check list` (`pr-check-list.md`): status proposed
- `pr check rerun` (`pr-check-rerun.md`): status proposed
- `pr close` (`pr-close.md`): status proposed
- `pr create` (`pr-create.md`): status proposed
- `pr draft check` (`pr-draft-check.md`): status proposed
- `pr edit` (`pr-edit.md`): status proposed
- `pr mark-ready` (`pr-mark-ready.md`): status proposed
- `pr merge` (`pr-merge.md`): status proposed
- `pr queue remove` (`pr-queue-remove.md`): status proposed
- `pr rebase` (`pr-rebase.md`): status proposed
- `pr reopen` (`pr-reopen.md`): status proposed
- `pr title edit` (`pr-title-edit.md`): status proposed

### `repo`

- [`repo`](repo.md): status proposed
- `repo configure` (`repo-configure.md`): status proposed
- `repo view` (`repo-view.md`): status proposed

### `review`

- [`review`](review.md): status proposed
- `review check` (`review-check.md`): status proposed
- `review dismiss` (`review-dismiss.md`): status proposed
- `review draft create` (`review-draft-create.md`): status proposed
- `review policy check` (`review-policy-check.md`): status proposed
- `review post` (`review-post.md`): status proposed
- `review reply` (`review-reply.md`): status proposed
- `review thread list` (`review-thread-list.md`): status proposed
- `review thread reopen` (`review-thread-reopen.md`): status proposed
- `review thread resolve` (`review-thread-resolve.md`): status proposed

### `run`

- [`run`](run.md): status proposed
- `run clean` (`run-clean.md`): status proposed
- `run diff view` (`run-diff-view.md`): status proposed
- `run keep` (`run-keep.md`): status proposed
- `run log view` (`run-log-view.md`): status proposed
- `run send` (`run-send.md`): status proposed
- `run stop` (`run-stop.md`): status proposed
- `run sweep` (`run-sweep.md`): status proposed
- `run view` (`run-view.md`): status proposed
- `run wait` (`run-wait.md`): status proposed

### `secret`

- [`secret`](secret.md): status proposed
- `secret create` (`secret-create.md`): status proposed
- `secret delete` (`secret-delete.md`): status proposed
- `secret edit` (`secret-edit.md`): status proposed
- `secret field read` (`secret-field-read.md`): status proposed
- `secret list` (`secret-list.md`): status proposed
- `secret move` (`secret-move.md`): status proposed
- `secret repo add` (`secret-repo-add.md`): status proposed
- `secret view` (`secret-view.md`): status proposed

### `session`

- [`session`](session.md): status proposed
- `session archive fetch` (`session-archive-fetch.md`): status proposed
- `session export` (`session-export.md`): status proposed
- `session record` (`session-record.md`): status proposed

### `slot`

- [`slot`](slot.md): status proposed
- `slot check` (`slot-check.md`): status proposed
- `slot count` (`slot-count.md`): status proposed

### `ssh`

- [`ssh`](ssh.md): status proposed
- `ssh check` (`ssh-check.md`): status proposed
- `ssh result view` (`ssh-result-view.md`): status proposed
- `ssh run` (`ssh-run.md`): status proposed
- `ssh serve` (`ssh-serve.md`): status proposed
- `ssh stop` (`ssh-stop.md`): status proposed

### `version`

- [`version`](version.md): status proposed
- `version view` (`version-view.md`): status proposed

### `workflow`

- [`workflow`](workflow.md): status proposed
- `workflow run rerun` (`workflow-run-rerun.md`): status proposed

### `worktree`

- [`worktree`](worktree.md): status proposed
- `worktree sweep` (`worktree-sweep.md`): status proposed

## Page template

Every command page uses the sections below. Where the design is silent, write "Not specified in the design."

```markdown
---
type: Design Appendix
title: <command path>
description: <one-line summary>
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# <command path>

## Name

## Synopsis

## Description

## Options

## Subcommands

## Input

## Output

## Exit status

## Environment

## Files

## Configuration

## Examples

## Errors

## See also

## Notes
```

- `Options`: list each flag with type, default, env var, and config key.
- `Subcommands`: present on root and group roots, listing child commands.
- `Output`: describe both plain or human text and `--json` shapes.
- `Notes`: record the Python command replaced and the design part that specifies it.
