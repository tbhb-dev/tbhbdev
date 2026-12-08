---
type: Standard
id: time
practice: software-development
title: Time standard
description: Store times in Coordinated Universal Time, measure durations with a monotonic clock, and show times in the operator's zone.
status: active
owner: tools
updated: "2026-12-08"
---

# Time standard

## Purpose

Use this standard to keep stored times comparable across hosts and to keep elapsed-time measurements correct when the wall clock changes.
It states how code stores a time, measures a duration, and shows a time to an operator.

## Scope

This standard applies to every language in this repository. It covers times in files, logs, records, messages, and network payloads, and the clocks that code reads to measure elapsed time.
Rule IDs use the prefix `time`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `time-001` | `must` | Store and transmit every point in time in Coordinated Universal Time (UTC), and never store a local time. | Records from different hosts and zones sort and compare without conversion. | Pull request review |
| `time-002` | `must` | Write a stored timestamp as an RFC 3339 string with a `Z` suffix, or as integer seconds since the Unix epoch when a protocol requires a number. | Every reader parses one unambiguous form. | Pull request review |
| `time-003` | `must` | Create a stored timestamp through the one shared timestamp helper of the language, and don't format a clock reading in place. | One helper keeps the zone, precision, and format the same everywhere. | Pull request review |
| `time-004` | `must` | Measure a duration, timeout, or deadline with a monotonic clock, and never by subtracting wall-clock readings. | A clock adjustment can't make an elapsed time negative or stretch a timeout. | Pull request review |
| `time-005` | `should` | Take the current time as a parameter or an injected clock in domain code, and read the system clock only at the edge of the program. | A test fixes the time without patching a global. | Pull request review |
| `time-006` | `must` | Convert a stored time to the operator's zone only when showing it to a person, and keep the UTC value in machine output. | Human output reads naturally, and machine output stays stable across hosts. | Pull request review |
| `time-007` | `must` | Show a time to a person in the zone the operator configures, or in the host zone when none is configured, with the zone offset or name next to it. | A reader can tell which instant a displayed time means. | Pull request review |
| `time-008` | `must` | Record an exception to this standard under Exceptions with its rule ID, scope, and reason. | A reader can trace each departure to one rule. | Pull request review |

**Retired IDs (never reused):** none.

## How it's checked

Reviewers check each change that reads a clock, stores a time, or shows one against the rules on this page.
A reviewer who finds a stored local time, a duration taken from wall-clock readings, or a clock reading formatted in place requests a change or asks for an Exceptions entry.

## Exceptions

- `time-003`: No shared timestamp helper exists yet in any language. Code that calls the system clock and converts the result to UTC in place (for example the backup archive name in `ops/apps/ca/backup/backup.py`, `stamp` in `ops/packages/tbhbops-cli/src/tbhbops_cli/token_policy.py`, and `time.Now().UTC()` in `factory/event-gateway/cmd/event-gateway/`) may stay until the helper lands. New code that stores a timestamp waits for the helper or adds a follow-up issue.
- `time-004`: Code may read the wall clock to compare with a time that another system supplied, such as a file modification time or a token expiry, because a monotonic reading has no meaning outside its process. Examples are the age cutoffs in `ops/packages/tbhbops/src/tbhbops/mac_snapshot_thin.py` and `ops/packages/tbhbops/src/tbhbops/bazel_output_base_reaper.py`.
- `time-006`: The session-context hook shows the local time to an agent, because the agent reasons about the host it runs on.

## Related

- [Standard for writing standards](standards.md)
- [Configuration standard](configuration.md)
- [Repository instructions](../../AGENTS.md)
