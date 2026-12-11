---
type: Standard
id: python-security
practice: software-development
title: Python security standard
description: Start child processes from argument lists, parse untrusted input safely, and keep secrets and file modes tight.
status: active
owner: tools
updated: "2026-12-11"
---

# Python security standard

## Purpose

Use this standard to stop Python code from running untrusted input and from leaking secrets, and to make each connection verified.
Stable rule IDs (`python-security-NNN`) let reviews and build briefs cite the same obligation as the wording evolves.

## Scope

This standard covers child processes, untrusted input, secrets, files, and outbound calls in any first-party Python project. The [security standard](security.md) sets the rules that apply to every language.
The [Python standard](python.md) sets the language version, typing, and lint rules that these rules build on.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `python-security-001` | `must` | Start a child process from an argument list with a timeout, through `tbhbdev.support.process.run`. | A list prevents shell injection, and a timeout stops a hung child. | `//factory/cli:bandit_test` (`B602`) and pull request review |
| `python-security-002` | `must` | Pass a child process an explicit environment with only the variables it needs. | A child never inherits a secret it doesn't use. | Pull request review |
| `python-security-003` | `must` | Parse YAML with `yaml.safe_load`, and never load a pickle from outside the process. | A loader that builds objects runs code from the input. | `//factory/cli:bandit_test` (`B301`, `B506`) |
| `python-security-004` | `must` | Check untrusted input against a schema before code uses it. | A rejected input stops at the edge. | Pull request review |
| `python-security-005` | `must` | Read each secret from the secret store at the point of use, and never write one to a log, a span, an error message, or a file in the repository. | A secret that never leaves the store can't leak from a log. | `lint-baselines` preflight stage (secret scan) and pull request review |
| `python-security-006` | `must` | Create a file for a secret with mode `0o600`, and a directory for it with mode `0o700`. | Other users on the host can't read it. | Pull request review |
| `python-security-007` | `must` | Join a path from untrusted input to a base directory, and refuse a result outside the base. | A crafted name can't leave the directory. | Pull request review |
| `python-security-008` | `must` | Verify the certificate on each outbound call, and never pass `verify=False`. | An unverified connection accepts any peer. | `//factory/cli:bandit_test` (`B501`) |
| `python-security-009` | `must` | Give each outbound call a timeout. | A hung peer can't hang the tool. | `//factory/cli:ruff_test` (`S113`) |
| `python-security-010` | `must` | Pass `pip-audit` with fresh advisories in CI, and fix or record each finding. | A known-vulnerable dependency is reported before merge. | `//factory/cli:pip_audit_test` |

## How it's checked

`//factory/cli:bandit_test` and `//factory/cli:pip_audit_test` run over the package. Reviewers check the rules that cite pull request review.

## Exceptions

- `python-security-001`: modules that call `subprocess.run` directly predate the helper. Route a call through the helper when you next change it.

## Related

- [Python standard](python.md)
- [Security standard](security.md)
- [Go security standard](go-security.md)
