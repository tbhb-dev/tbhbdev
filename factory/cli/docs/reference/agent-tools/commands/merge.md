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

## Bypass review requirements

`merge N --bypass --expect-head SHA` requires an approval at the specified head and refuses managed agent runs. Every branch commit must have a `Generated-by` trailer. The branch attribution and approval must specify a known model provider, and the approval must come from a provider that wrote none of the branch's commits. A failed or cancelled check prevents the merge.

## Re-arming auto-merge

`merge N --rearm` turns auto-merge off with `gh pr merge --disable-auto` and then runs the usual merge, which arms it again. A pull request that sits clean and approved with auto-merge armed but never queued enters the merge queue once its checks pass. `--rearm` can't go with `--bypass`.

## The merge queue and the message

A merge queue ignores `gh pr merge --subject` and `--body-file`. It builds the merge commit from the body of the pull request. When the branch requires a queue, `merge` leaves a matching body alone, because an edit restarts CI. A body that differs, such as a Renovate update list, goes in first through `gh pr edit`. Then `merge` enqueues. A bypass merge skips the queue and sends the subject and message to the merge API. `--dry-run` prints the `gh pr edit` command ahead of the merge command when an edit is due. Pending checks with auto-merge armed print `auto-merge armed, waiting on checks` and exit 0.
