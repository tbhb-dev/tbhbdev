---
type: Standard
id: go-security
practice: software-development
title: Go security standard
description: Go rules for secrets, input checks, outbound calls, permissions, and vulnerability scans.
status: active
owner: tools
updated: "2026-12-08"
---

# Go security standard

<!-- cspell:words bodyclose gosec govulncheck noctx -->

## Purpose

Use this standard to protect secrets and inputs in Go code, bound its outbound calls, tighten its file permissions, and catch known vulnerabilities before release.
Stable rule IDs (`go-security-NNN`) let reviews and checks cite the same obligation as wording evolves.

## Scope

This standard applies to all Go modules and Go source in this repository.
It states Go rules only. The language-neutral security standard owns credential sources, redaction policy, and security debt.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `go-security-001` | `must` | Don't write a credential or key as a Go literal, including in tests. Read it through an injected resolver at the adapter that uses it. | A literal in source reaches every clone and build log. | `golangci_lint_test` (`gosec` G101) and pull request review |
| `go-security-002` | `must` | Wrap each secret in a named type whose `String`, `GoString`, `LogValue`, and `MarshalText` methods return a fixed mask. | A secret passed to `log/slog` or `fmt` stays masked without a call-site rule. | Pull request review |
| `go-security-003` | `must` | Decode untrusted input into a typed value, reject unknown fields, and bound the bytes read with `io.LimitReader` or `http.MaxBytesReader`. | A bounded, typed decode rejects malformed or oversized input before any policy runs. | Pull request review |
| `go-security-004` | `must` | Open a path that comes from untrusted input with `os.Root` or after `filepath.IsLocal` accepts it. | A name such as `../x` can't reach a file outside the intended directory. | `golangci_lint_test` (`gosec` G304 and G305) and pull request review |
| `go-security-005` | `must` | Start a child process with `exec.CommandContext`, a fixed program, and a separate argument list. Don't pass input to a shell. | A shell turns input text into commands. | `golangci_lint_test` (`gosec` G204) |
| `go-security-006` | `must` | Build each outbound request with `http.NewRequestWithContext` and close each response body. | A caller can cancel the request, and a connection isn't leaked. | `golangci_lint_test` (`noctx`, `bodyclose`) |
| `go-security-007` | `must` | Give each outbound client a total timeout, Transport Layer Security (TLS) 1.2 or later, a fixed destination, and explicit redirect and proxy settings. | A stalled or redirected call can't reach a host the caller didn't choose. | `golangci_lint_test` (`gosec` G402) and pull request review |
| `go-security-008` | `must` | Create files with mode `0o600` and directories with `0o700`, unless the content is public and the code says so. | Another local user can't read a file that holds state or credentials. | `golangci_lint_test` (`gosec` G301, G302, and G306) |
| `go-security-009` | `must` | Pass `govulncheck_test` and `go_mod_scan_test` on every Go module. | A known vulnerable dependency or call fails a check before release. | `govulncheck_test` and `go_mod_scan_test` |

**Retired IDs (never reused)**: none.

## How it's checked

`golangci_lint_test` runs the `gosec`, `noctx`, and `bodyclose` linters from the repository's default-all configuration on every Go module.
Each module declares `govulncheck_test` and `go_mod_scan_test`. A new vulnerability advisory can fail them with no code change, so fix the dependency or record the advisory as a security debt entry under the language-neutral standard.
Reviewers check the rules that cite pull request review against changed Go files and cite the rule ID in each finding.

## Exceptions

Record an inline `gosec` exception as `// nolint:gosec // REASON`, and give the actual reason.
Otherwise this standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Go standard](go.md)
- [Go boundaries standard](go-boundaries.md)
- [Configuration standard](configuration.md)
