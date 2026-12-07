---
description: Draft architecture decision records from GitHub Decision issues.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    at: "2026-11-24T19:58:00Z"
status: stable
tags: [decisions, records]
title: Decision record commands
type: Reference
---

# Decision record commands

<!-- cspell:words adrs -->

`tbhbdev adr new --from-decision N` reads issue `N` from the current clone's GitHub origin. Use `--repo OWNER/REPO` to read from another repository. The issue must be an open Decision that proposes an architecture decision record and has no link to the record's pull request.

```sh
tbhbdev adr new --from-decision 42
tbhbdev adr new --from-decision 42 --repo OWNER/REPO --dir adrs --supersedes 0007
```

The command writes `adrs/NNNN-<slug>.md` relative to the current directory and prints the path. Use `--dir DIR` to change the directory. The draft starts with the issue's title, question, recommended option, and undo text. Review the wording and finish the record before opening its pull request. The command prints any findings from the record body check to standard error.

With `--supersedes NNNN`, the draft links to the replaced record. The command also marks that record deprecated and adds the new record's number to its frontmatter.

## Find Decision records

Use `tbhbdev issue decision show ID` or `tbhbdev issue decision view OWNER/REPO#N` to read one record. Use `tbhbdev issue decision search TEXT` to search titles and issue bodies, or `tbhbdev issue decision list` to read the full set. Each command reports the snapshot age, issue state, record validity, recorded decider, actual decision maker, basis, and visible links. Add `--history` for the dates of linked Decision records.

Use `tbhbdev issue decision precedent TEXT --at YYYY-MM-DD --scope SCOPE` to follow replacements and amendments in force on that date. Repeat `--scope` to match any of those scope labels. Records with empty scope also match. Precedent returns up to ten records. All read commands accept `--at` and default to the current UTC date.

The commands read the published snapshot for the configured credential and repository set. Use `--repo OWNER/REPO` for each repository in the set and `--fresh` to refresh it. Use `--json` for compact output.

A basis of `issue:OWNER/REPO#N` can establish operator authority when the Operator authored that Decision issue. A basis of `issue:OWNER/REPO#N#issuecomment-N` can establish it when the Operator authored the cited comment on that issue with a line of the form `Decision: ID`. The reader checks authors and edit dates from the snapshot. Missing endpoints and pending issue writes make authority unknown. Relayed text remains available in search.
