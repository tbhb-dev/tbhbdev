---
description: Merging an approved pull request.
generated:
  - role: generated
    harness: codex:0.177.1
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:e225e5bda2ce56ba
    at: "2026-12-23T21:04:00Z"
status: stable
tags: [agent-tools]
title: Merge
type: Reference
---

# Merge

`merge` merges an approved pull request, with a merge commit when the repository allows one and a squash otherwise.

## Merging around the queue

`merge N --bypass --expect-head SHA --reason TEXT` merges a pull request of `tbhb-dev/afakt` or `tbhb-dev/tbhbdev` without the merge queue. It's for the coordinating session, so it admits only a Claude Code session with a session ID and outside a managed run. It refuses a run with `TBHBDEV_AGENT_RUN` or `TBHBDEV_RUN_NAME` set, any other caller, and a session that wrote or opened the pull request.

The merge needs all of these:

- An approval at `SHA`, the current head.
- A `Generated-by` trailer on every branch commit. The commits and the approval name a known model provider, and the approving provider built none of the branch.
- No conflict, and no failed or cancelled check.
- A reason in `--reason`.

A pending check stops the merge, unless you add `--allow-pending`. With that option, the checks that already ran must still pass, and GitHub may report the pull request as `BLOCKED` or `UNSTABLE`.

The reason, the option and the names of the pending checks go into `bypass-merges.jsonl` in the user store, and the reason and names also print as one line. Renovate's pull requests have no `Generated-by` trailer, so the bypass refuses them.

## Re-arming auto-merge

`merge N --rearm` turns auto-merge off with `gh pr merge --disable-auto` and then runs the usual merge, which arms it again. A pull request that sits clean and approved with auto-merge armed but never queued enters the merge queue once its checks pass. `--rearm` can't go with `--bypass`.

## The merge queue and the message

A merge queue ignores `gh pr merge --subject` and `--body-file`. It builds the merge commit from the body of the pull request. When the branch requires a queue, `merge` leaves a matching body alone, because an edit restarts CI. A body that differs, such as a Renovate update list, goes in first through `gh pr edit`. Then `merge` enqueues. A bypass merge skips the queue and sends the subject and message to the merge API. `--dry-run` prints the `gh pr edit` command ahead of the merge command when an edit is due. Pending checks with auto-merge armed print `auto-merge armed, waiting on checks` and exit 0.
