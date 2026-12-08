---
description: Creating, linking, and picking up issues.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:b6da2d7e9e518aa3
    at: "2026-12-07T20:18:36Z"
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

Use `tbhbdev issue link ISSUE --parent PARENT`, `--blocked-by BLOCKER`, or `--duplicate-of CANONICAL` to link existing issues.
With `issue link`, a bare issue number refers to the current repository's origin.
Add `--remove` to remove the specified relationship.
Successful writes print JSON with the `issue` and `target` references and the `forward` and `reverse` relationship names.
Marking an issue as a duplicate closes it, and removing the duplicate relationship reopens it.
Related work links are informational. A pull request prerequisite is satisfied once the pull request merges.

`tbhbdev issue link-sub PARENT CHILD` adds a sub-issue, and `unlink-sub PARENT CHILD` removes it.
A private issue can have a public sub-issue only when the parent is a Feature and the child is a Task, Defect, Chore, Spike, or Research issue.
`block BLOCKED --by BLOCKER` adds a dependency, and `unblock BLOCKED --by BLOCKER` removes it.
Use `--blocked-by` as an alias for `--by`, or pass `BLOCKER --blocking BLOCKED` to specify the blocker first.
Use `owner/repo#N` for a qualified issue reference or `'#N'` for an issue in the current repository's origin.
GitHub requires the same repository owner for the parent and child when adding a sub-issue.
With `--dry-run`, parent and blocker operations print the numeric ID payload as JSON, and duplicate operations print the relationship they would change.
This mode skips the write and audit entry.

Use `tbhbdev issue pickup CONTEXT --repo OWNER/REPO` to select eligible issues in plan order.
The JSON context supplies an ID map, ordered plans with slot limits, and watcher history.
The command reports the selected IDs, each issue's plan memberships, and any reasons it could not be selected.
Pass `--snapshot` to read a cached snapshot up to five minutes old, and use `--plan`, `--parent`, or `--blocker` to filter the report.

## Seal a recovery bundle

`tbhbdev issue export --repo OWNER/REPO --recovery DIR` writes a private JSON bundle to standard output.
Supply a checkpoint captured for the same repository scope and issue journal watermark.
Close any gaps in the checkpoint and retry the export if it exits with problems.

In `DIR/manifest.json`, supply these fields.

- `repositories` is the sorted list of lowercase repository names.
- `watermarks` contains the issue journal positions `start` and `end`. Both positions must equal the checkpoint watermark.
- `revisions` maps issue addresses to objects with `node_id`, `github` (the export's `revisions` object), and `journal` (the export's `journal_revision`).
- `payloads` maps each payload name to its total record `count` and ordered `pages` array of SHA-256 digests.

Include `plan_order`, `leases`, `retries`, `timers`, `seen_revisions`, `completed_keys`, and `watcher_history` through the end watermark.
Also include the `picker` and `precedent` snapshot rows used for replay.
Write each page as a UTF-8 JSON array named `NAME-1.json`, `NAME-2.json`, and so on.
Use a zero count and an empty page list for a payload with no records.
Page digests cover the original file bytes.

A successful export embeds the pages and adds the issue count and digest to its manifest.
The manifest and issue digests use JSON with sorted keys, ASCII escaping, and no whitespace between tokens.
`tbhbdev issue restore BUNDLE --staging DIR` checks the seal before planning the issue restore.

For a sealed bundle, restore also installs `plans/PLAN.json` positions and `state/NAME.json` watcher state, with issue references rewritten to the restored slugs.
It merges plan positions three ways against the positions of the previous restore, so unrelated staging edits stay.
A position edited both in staging and in the bundle is reported by issue ID as a conflict, and nothing is installed.
