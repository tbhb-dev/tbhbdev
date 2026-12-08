---
type: Standard
id: dependencies
practice: software-development
title: Dependencies standard
description: Lock files, digest pins, the Renovate cooldown, reasons for new dependencies, budgets, and scans for every language.
status: active
owner: tools
updated: "2026-12-08"
---

# Dependencies standard

## Purpose

Use this standard to keep every third-party dependency reproducible, reviewed, and scanned, whatever its language.
Stable rule IDs (`dependencies-NNN`) let reviews, build briefs, and checks cite the same obligation as wording evolves.

## Scope

This standard applies to every package manager, toolchain pin, GitHub Actions reference, and container image in this repository.
Language standards add rules for their own ecosystem, such as the [Go standard](go.md) for `go.mod` and `go.sum`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `dependencies-001` | `must` | Commit a lock file beside each manifest, and change the two together. | A build resolves the same versions on every host. | `go_mod_tidy_test` for Go modules and pull request review for other lock files |
| `dependencies-002` | `must` | Pin a GitHub Actions reference to a full commit SHA with a version comment, and pin a container image by digest. | A moved tag or image can't change what a build runs. | `zizmor_test` (unpinned uses) and pull request review for images |
| `dependencies-003` | `must` | Apply a 5-day minimum release age to every major, minor, patch, and digest update from a third party. | Most supply-chain attacks are noticed and withdrawn within that window. | `renovate_grouping_test` and `lock_cooldown_test` (the Python lock) |
| `dependencies-004` | `must` | Let a security update skip the cooldown and keep its own pull request. | A known vulnerability is fixed without waiting. | `renovate_grouping_test` (`test_security_updates_skip_cooldown`) |
| `dependencies-005` | `must` | State in the pull request why a new dependency is needed and why the standard library or an existing dependency doesn't serve. | A reviewer weighs each new dependency's cost against its benefit. | Pull request review |
| `dependencies-006` | `must` | Leave a package's reach, size, and complexity ceilings unchanged when adding a dependency, and cut the reach instead. | A dependency doesn't widen what a package pulls in without notice. | Pull request review |
| `dependencies-007` | `must` | Scan each ecosystem's locked closure for known vulnerabilities in a Bazel test. | A vulnerable version fails a check before it merges. | `govulncheck_test`, `go_mod_scan_test`, and `pip_audit_test` |
| `dependencies-008` | `must` | Give each held update a `description` that names the migration and the condition that lifts the hold. | A hold can't outlive its reason unnoticed. | Pull request review |

**Retired IDs (never reused):** none.

## How it's checked

Reviewers check each change that adds or updates a dependency against this page.
Each language's Bazel tests (`go_mod_tidy_test`, `go_mod_scan_test`, `govulncheck_test`, `pip_audit_test`) fail on a stale lock file or a known vulnerability.
The Renovate preset tests fail when the cooldown or the security bypass changes.
A rule that names only review has no automated check yet; a reviewer cites the evidence in the pull request.
`renovate_holds_test` keeps the two current holds in place.

## Exceptions

- `dependencies-002`: the Debian image in the Molecule fixture under `lib/rules/ansible/e2e` is a tag without a digest. The fixture exercises a role and ships nothing. Pin it when the fixture next changes.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Repository instructions](../../AGENTS.md)
