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

## The merge queue and the message

`gh pr merge --subject` and `--body-file` don't reach a merge queue. The queue builds the merge commit from the pull request's body, not from the message that `merge` passes. When the branch requires a queue, `merge` first sets the pull request body to the composed message body with `gh pr edit`, then enqueues. The composed body has no `Opened-by` line, so the PR body loses it. A merge that bypasses the queue sends the subject and message to the merge API instead. `--dry-run` prints the `gh pr edit` command before the merge command.
