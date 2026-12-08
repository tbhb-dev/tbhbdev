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

Use this standard to keep state files and ledgers readable after a crash, a concurrent writer, or a format change.
It states how to replace a state file, append to a ledger, lock a writer, and version a layout.

## Scope

This standard applies to every file that the repository's tools write and read again, in any language. It doesn't cover files that a person edits by hand, such as configuration.
Rule IDs use the prefix `data-formats`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `data-formats-001` | `must` | Replace a state file by writing a temporary file in the same directory, flushing it to disk, and renaming it over the target. | A reader sees the old file or the new file and never a partial one. | Pull request review |
| `data-formats-002` | `must` | Flush the parent directory after a rename that a later step relies on. | The rename survives a crash that follows it. | Pull request review |
| `data-formats-003` | `must` | Create a state file or ledger with mode `0600` unless a documented reader needs a wider mode. | Other accounts can't read run state by default. | Pull request review |
| `data-formats-004` | `must` | Write a ledger as UTF-8 JSON Lines: one JSON object per line, ended by a newline, with no embedded line break. | A reader can parse each line alone. | Pull request review |
| `data-formats-005` | `must` | Append to a ledger and never rewrite or truncate it in place. | An earlier entry stays as it was written. | Pull request review |
| `data-formats-006` | `must` | Write each ledger entry with one append call on a file opened for append, and flush it to disk before reporting success. | A crash or a second writer can't leave half an entry between whole ones. | Pull request review |
| `data-formats-007` | `must` | Lock a stable sibling lock file with an exclusive advisory lock before each append or each read-modify-write cycle, and lock a file that no writer replaces. | Two writers can't interleave, and a rename doesn't move the lock out from under a waiter. | Pull request review |
| `data-formats-008` | `must` | Give each file layout an integer version, increase it when a field is renamed, removed, or changes meaning, and don't reuse a number. | A reader outside the repository can tell which field names a row uses. | Pull request review |
| `data-formats-009` | `must` | Make a reader ignore unknown fields and reject a version newer than it supports with an error that names both versions. | An older reader neither misreads nor drops data silently. | Pull request review |
| `data-formats-010` | `should` | Skip a malformed or truncated final ledger line when reading, and report it instead of failing the whole read. | One interrupted write doesn't hide the entries before it. | Pull request review |

**Retired IDs (never reused):** none.

## How it's checked

Reviewers check each rule against this page. No automated check covers these rules yet, so the author names the write path, the lock, and the version field in the pull request when a change adds or edits a state file or a ledger.
The lock and atomic-write helpers in `factory/cli/src/tbhbdev/support` are the shared Python implementations. A change that writes state with its own code explains why in the pull request.

## Exceptions

These writers predate the standard and don't yet follow it. Each one is a known breach, and a change that touches it should bring it into line.

- `data-formats-001` and `data-formats-002`: the issue store write in `factory/cli/src/tbhbdev/issue.py` writes the target file in place without a temporary file or a flush.
- `data-formats-006`: the merge write ledger in `factory/cli/src/tbhbdev/merge/write.py` appends under a lock but doesn't flush to disk, and a failed append only prints a warning.
- `data-formats-001`: the telemetry counter in `lib/telemetry/src/tbhb_telemetry/instrumentation.py` renames a temporary file without flushing it first.
- `data-formats-008`: the run index uses a version number, but the merge write ledgers and the audit receiver segments carry none.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Repository instructions](../../AGENTS.md)
