---
type: Standard
id: security
practice: software-development
title: Security standard
description: Language-neutral rules for credential references, the gitleaks text path, inbound checks, outbound timeouts, file modes, scans, and security debt.
status: active
owner: tools
updated: "2026-12-08"
---

# Security standard

## Purpose

Use this standard to keep credentials, untrusted input, network calls, and file permissions safe in every language the repository uses.
Stable rule IDs (`security-NNN`) let reviews, build briefs, and checks cite the same obligation as wording evolves.

## Scope

This standard applies to all source, configuration, build, test, and documentation files in this repository, whatever the language.
Language standards add rules for their own tools and don't replace these.
Rule IDs use the prefix `security`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `security-001` | `must` | Store a credential as a reference (a secret-manager URI or an environment variable name), never as its value, in source, configuration, fixtures, logs, and documentation. | Reviewers can read a committed reference without seeing the secret. | `//:gitleaks_history_test` and pull request review |
| `security-002` | `must` | Resolve a credential reference where the code uses it, and keep the resolved value in memory. | A secret kept out of files and logs can't leak from them. | Pull request review |
| `security-003` | `must` | Mask a credential in every report, error message, and log line, including a debug line. | Output travels to places that the secret's owner doesn't control. | Pull request review |
| `security-004` | `must` | Scan every text file in each commit with gitleaks, using the repository's `.gitleaks.toml`, and fail the change on a finding. | One text path catches a secret before it enters history. | `//:gitleaks_history_test` |
| `security-005` | `must` | Add a gitleaks allowlist entry only with a description and the narrowest path, rule, and regular expression that cover the case. | A broad allowlist hides the next real secret. | Pull request review of `.gitleaks.toml` |
| `security-006` | `must` | Check the type, size, and range of every inbound value (flag, environment variable, file, request, or message) before use. | Unchecked input is the common route to a defect that an attacker can use. | Pull request review |
| `security-007` | `must` | Authenticate the sender of every inbound network request or message before acting on it, and reject an unauthenticated one. | A request from an unknown party must not change state. | Pull request review |
| `security-008` | `must` | Give every outbound network call an explicit timeout or deadline. | A stalled peer can't hold a process or a worker forever. | Pull request review |
| `security-009` | `should` | Bound each retry loop by a count or a deadline, and back off between attempts. | An unbounded retry turns a brief outage into a long one. | Pull request review |
| `security-010` | `must` | Create a file that stores a credential, a key, or private state with a mode that denies group and other access (`0600`, or `0700` for a directory). | Other users on the host can't read the file. | Pull request review |
| `security-011` | `must` | Scan dependencies and workflows for known vulnerabilities with the repository's scan targets, and fix or record each finding before merge. | A known flaw can't enter a release unnoticed. | `govulncheck_test`, `go_mod_scan_test`, and `//:zizmor_test` |
| `security-012` | `must` | Record each known breach of this standard under Exceptions with its rule ID, scope, and reason, or in a follow-up issue that the Exceptions entry names. | Each recorded breach has an owner and a way to track it. | Pull request review |

**Retired IDs (never reused):** none.

## How it's checked

`//:gitleaks_history_test` scans the commits of a pull request with `.gitleaks.toml`. The language scan targets run in CI on each pull request.
Reviewers check each rule whose `enforced_by` cites pull request review against the changed files. When a reviewer finds a breach, the change needs a fix or an Exceptions entry.

## Exceptions

This standard has no recorded breaches. Add one here with its rule ID, scope, and reason, or link the follow-up issue, before merging a change that departs from a rule.

## Related

- [Standard for writing standards](standards.md)
- [Configuration standard](configuration.md)
- [Go standard](go.md)
- [Repository instructions](../../AGENTS.md)
