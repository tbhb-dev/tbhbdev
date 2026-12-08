---
type: Standard
id: data-formats
practice: software-development
title: Data formats standard
description: Language-neutral rules for atomic state writes, append-only JSON Lines ledgers, locking, and schema versions.
status: active
owner: tools
updated: "2026-12-08"
---

# Data formats standard

## Purpose

Use this standard to keep state files and ledgers readable after a crash or a format change, and when two writers meet.
It covers state file replacement, ledger appends, writer locks, and layout versions.

## Scope

This standard applies to every file that the repository's tools write and read again, in any language. It doesn't cover files that a person edits by hand, such as configuration.
Rule IDs use the prefix `data-formats`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `data-formats-001` | `must` | Replace a state file in two steps. Write and flush a temporary file in the same directory, then rename it over the target. | A reader sees the old file or the new file and never a partial one. | Pull request review |
| `data-formats-002` | `must` | Flush the parent directory after a rename that a later step relies on. | A crash right after the rename leaves the new file in place. | Pull request review |
| `data-formats-003` | `must` | Create a state file or ledger with mode `0600` unless a documented reader needs a wider mode. | Other accounts can't read run state by default. | Pull request review |
| `data-formats-004` | `must` | Write a ledger as UTF-8 JSON Lines: one JSON object per line, each ended by a newline. A line breaks only at its end. | A reader can parse each line alone. | Pull request review |
| `data-formats-005` | `must` | Append to a ledger and never rewrite or truncate it in place. | An earlier entry keeps its content. | Pull request review |
| `data-formats-006` | `must` | Write each ledger entry with one append call on a file opened for append. Flush it to disk before reporting success. | A crash or a second writer leaves each entry whole. | Pull request review |
| `data-formats-007` | `must` | Take an exclusive advisory lock on a stable sibling lock file before each append or read-modify-write cycle. Never lock a file that a writer replaces. | Writers take turns, and a rename leaves the lock in place for each waiter. | Pull request review |
| `data-formats-008` | `must` | Give each file layout an integer version. Increase it when a field changes name or meaning or leaves the layout, and reuse no number. | A reader outside the repository can tell which layout a row follows. | Pull request review |
| `data-formats-009` | `must` | Make a reader ignore unknown fields and reject a version newer than it supports with an error that states both versions. | An older reader doesn't misread a newer layout or drop its data. | Pull request review |
| `data-formats-010` | `should` | Skip a malformed or truncated final ledger line when reading, and report it instead of failing the whole read. | One interrupted write doesn't hide the entries before it. | Pull request review |

**Retired IDs (never reused):** none.

## How it's checked

Reviewers check each rule against this page. No automated check covers these rules yet, so a change that adds or edits a state file or a ledger states the write path, the lock, and the version field in the pull request.
The lock and atomic-write helpers in `factory/cli/src/tbhbdev/support` are the shared Python implementations. A change that writes state with its own code explains why in the pull request.

## Exceptions

These writers predate the standard and don't yet follow it. Each one is a known breach, and a change that touches it should bring it into line.

- `data-formats-001` and `data-formats-002`: the issue store write in `factory/cli/src/tbhbdev/issue.py` writes the target file in place and skips the temporary file and the flush.
- `data-formats-006`: the merge write ledger in `factory/cli/src/tbhbdev/merge/write.py` appends under a lock but doesn't flush to disk, and a failed append prints a warning and goes on.
- `data-formats-001`: the telemetry counter in `lib/telemetry/src/tbhb_telemetry/instrumentation.py` renames a temporary file without flushing it first.
- `data-formats-008`: the run index has a version number, but the merge write ledgers and the audit receiver segments have none.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Repository instructions](../../AGENTS.md)
