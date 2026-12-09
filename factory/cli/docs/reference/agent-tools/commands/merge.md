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

A merge queue ignores `gh pr merge --subject` and `--body-file`. It builds the merge commit from the body of the pull request. When the branch requires a queue, `merge` first writes the composed message body into the PR with `gh pr edit`, then enqueues. That edit drops the `Opened-by` line from the PR. A bypass merge skips the queue and sends the subject and message to the merge API. `--dry-run` prints the `gh pr edit` command ahead of the merge command.
