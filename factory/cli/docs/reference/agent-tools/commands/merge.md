---
description: Merging an approved pull request.
generated:
  - role: generated
    harness: claude-code:2.1.319
    model: anthropic:claude-sonnet-5-5
    effort: high
    surface: sdk-cli
    session: sha-256-64:e23dce32b8825437
    at: "2026-11-26T03:16:54Z"
status: stable
tags: [agent-tools]
title: Merge
type: Reference
---

# Merge

`merge` merges an approved pull request, with a merge commit when the repository allows one and a squash otherwise.

## Re-arming auto-merge

`merge N --rearm` turns auto-merge off with `gh pr merge --disable-auto` and then runs the usual merge, which arms it again. A pull request that sits clean and approved with auto-merge armed but never queued enters the merge queue once its checks pass. `--rearm` cannot go with `--bypass`.

## The merge queue and the message

A merge queue ignores `gh pr merge --subject` and `--body-file`. It builds the merge commit from the body of the pull request. When the branch requires a queue, `merge` leaves a matching body alone, because an edit restarts CI. A body that differs, such as a Renovate update list, goes in first through `gh pr edit`. Then `merge` enqueues. A bypass merge skips the queue and sends the subject and message to the merge API. `--dry-run` prints the `gh pr edit` command ahead of the merge command when an edit is due. Pending checks with auto-merge armed print `auto-merge armed, waiting on checks` and exit 0.
