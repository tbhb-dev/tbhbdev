---
description: Creating issues, sub-issues and dependencies.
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
title: Issue commands
type: Reference
---

# Issue commands

`tbhbdev issue create --repo OWNER/REPO --type TYPE --title TEXT --body-file FILE` creates a GitHub issue from a recognized agent session.
Creating issues in `tbhb-dev/tbhbdev` is refused because the local vault is its issue tracker.
Repeat `--label L` to add labels.
Use `--parent` to set a parent and `--blocked-by` to set a blocker.
Both accept `N` or `'#N'` in the repository named by `--repo`, or `owner/repo#N` in another repository.
`--reason TEXT` adds a note to the local audit caller entry.
The command prints the issue URL and number before attempting the links.
A link refusal leaves the created issue open and exits with an error.

For types that `tbhbdev issue import --check` accepts, write the body using staged issue fields such as `criteria:` or `verification:` with list items and `evidence:` for supporting text.
Supply the type, title, and parent as command options.
Research and Decision skip the importer check.
The shared content scans apply to every type.
With `--dry-run`, the command prints the creation payload as JSON and skips the write, links, and audit entry.

Use `tbhbdev issue link ISSUE --parent PARENT` or `tbhbdev issue link ISSUE --blocked-by BLOCKER` to link existing issues.
With `issue link`, a bare issue number refers to the current repository's origin.
Add `--remove` to remove the specified relationship.

`tbhbdev issue link-sub PARENT CHILD` adds a sub-issue, and `unlink-sub PARENT CHILD` removes it.
A private issue can have a public sub-issue only when the parent is a Feature and the child is a Task, Defect, Chore, Spike, or Research issue.
`block BLOCKED --by BLOCKER` adds a dependency, and `unblock BLOCKED --by BLOCKER` removes it.
Use `--blocked-by` as an alias for `--by`, or pass `BLOCKER --blocking BLOCKED` to specify the blocker first.
Use `owner/repo#N` for a qualified issue reference or `'#N'` for an issue in the current repository's origin.
GitHub requires the same repository owner for the parent and child when adding a sub-issue.
With `--dry-run`, the command looks up the related issue and prints its numeric ID as JSON.
This mode skips the write and audit entry.

Use `tbhbdev issue pickup CONTEXT --repo OWNER/REPO` to select eligible issues in plan order.
The JSON context supplies an ID map, ordered plans with slot limits, and watcher history.
The command reports the selected IDs, each issue's plan memberships, and any reasons it could not be selected.
Pass `--snapshot` to read a cached snapshot up to five minutes old, and use `--plan`, `--parent`, or `--blocker` to filter the report.
