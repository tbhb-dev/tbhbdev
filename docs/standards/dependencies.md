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

Use this standard to make every third-party dependency reproducible, reviewed, and scanned in any language.
Stable rule IDs (`dependencies-NNN`) let reviews, build briefs, and checks cite the same obligation as wording evolves.

## Scope

This standard applies to every package manager, toolchain pin, GitHub Actions reference, and container image in this repository.
Language standards add rules for their own ecosystem, such as the [Go standard](go.md) for `go.mod` and `go.sum`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `dependencies-001` | `must` | Commit a lock file beside each manifest, and change the two together. | A build resolves the same versions on every host. | `go_mod_tidy_test` for Go modules and pull request review for other lock files |
| `dependencies-002` | `must` | Pin a GitHub Actions reference to a full commit hash with a version comment, and pin a container image by digest. | A moved tag or image can't change what a build runs. | `zizmor_test` (unpinned uses) and pull request review for images |
| `dependencies-003` | `must` | Wait 5 days after a third-party release before Renovate proposes a major, minor, patch, or digest update. | Maintainers and scanners withdraw a compromised release within that window. | `renovate_grouping_test` and `lock_cooldown_test` (the Python lock) |
| `dependencies-004` | `must` | Open a security update at once, without the cooldown, in its own pull request. | A known vulnerability gets its fix without a wait. | `renovate_grouping_test` (`test_security_updates_skip_cooldown`) |
| `dependencies-005` | `must` | Explain in the pull request why the change adds a dependency and why the standard library or an existing dependency doesn't serve. | A reviewer weighs each new dependency's cost against its benefit. | Pull request review |
| `dependencies-006` | `must` | When adding a dependency, leave the ceilings in the package's `BUILD.bazel` file for test reach, size, and complexity unchanged and trim imports instead. | A dependency can't widen what a package pulls in without review. | Pull request review |
| `dependencies-007` | `must` | Scan each ecosystem's locked closure for known vulnerabilities in a Bazel test. | A vulnerable version fails a check before it merges. | `govulncheck_test`, `go_mod_scan_test`, and `pip_audit_test` |
| `dependencies-008` | `must` | Give each held update a comment that states the planned migration and when to lift the hold. | A reader can tell when a hold has no reason left. | Pull request review |

**Retired IDs (never reused):** none.

## How it's checked

Reviewers check each dependency change against this page.
Bazel tests catch two failures: `go_mod_tidy_test` fails when the Go lock file is stale, and `go_mod_scan_test`, `govulncheck_test`, and `pip_audit_test` fail on a known vulnerability. The Renovate preset tests fail when the cooldown or the security bypass changes.
Review alone covers the other rules. Record the evidence in the pull request. `renovate_holds_test` adds a partial check for `dependencies-008`: it fails when either current hold disappears.

## Exceptions

- `dependencies-002`: the Debian image in the Molecule fixture under `lib/rules/ansible/e2e` is a tag without a digest. The fixture exercises a role and doesn't publish an image. Pin it when the fixture next changes.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Repository instructions](../../AGENTS.md)
