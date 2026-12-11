---
type: Standard
id: typescript-security
practice: software-development
title: TypeScript security standard
description: Protect secrets and inputs in TypeScript code and bound its outbound calls.
status: active
owner: tools
updated: "2026-12-11"
---

# TypeScript security standard

## Purpose

Use this standard to protect secrets and inputs in TypeScript code and to bound its outbound calls.
Failure details stay out of responses.
Stable rule IDs (`typescript-security-NNN`) let reviews and checks cite the same obligation as wording evolves.

## Scope

This standard applies to any TypeScript or web project in this repository or in another first-party tbhb-dev repository. That includes Workers, browser code, and Node build tooling.
It states TypeScript rules only. The language-neutral [security standard](security.md) owns credential sources, redaction policy, and security debt.
Browser rules, such as the content security policy and markup sanitizing, belong to the [web standard](web.md). The [TypeScript layout and build standard](typescript-layout.md) states the lifecycle hook and lock audit rules.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `typescript-security-001` | `must` | Don't write a credential, token, or key as a literal in TypeScript, JSON, or JavaScript configuration, including tests. Use a value that the test generates or a plainly fake name. | A literal in source reaches every clone, build log, and bundle. | `//:gitleaks_history_test` and pull request review |
| `typescript-security-002` | `must` | Compare a presented secret with a stored one by comparing their `SHA-256` digests, or with a constant-time comparison, never with `===` on the raw strings. | The time a comparison takes reveals nothing about the stored secret. | Pull request review |
| `typescript-security-003` | `must` | Reject a credential that matches entries for two different roles or owners. | An ambiguous token doesn't grant authority. A configuration mistake then fails closed. | `vitest_test` and pull request review |
| `typescript-security-004` | `must` | Match each request path and identifier header against an anchored regular expression before building a storage key or an outbound URL from it, and reject `.` and `..` segments. | The handler refuses a crafted path before it builds a key or a host outside the intended namespace. | `vitest_test` and pull request review |
| `typescript-security-005` | `must` | Check a declared `Content-Length` against a fixed upload limit before reading the body, and answer an oversize request with 413. | A client can't make the handler buffer or store an unbounded body. | `vitest_test` and pull request review |
| `typescript-security-006` | `must` | Don't call `eval`, `new Function`, or a string form of `setTimeout` or `setInterval`. | These turn data into code that runs with the program's authority. | `eslint_test` (`@typescript-eslint/no-implied-eval` in `strictTypeChecked`) and pull request review for direct `eval` |
| `typescript-security-007` | `must` | Give each outbound `fetch` an `AbortSignal.timeout` deadline. | A stalled upstream can't hold a request open until the platform kills it. See `security-008`. | Pull request review |
| `typescript-security-008` | `must` | Build each outbound URL from a constant origin in the source, and pass request input only as an encoded path segment, query value, or body field. | A request can't redirect a call to a host the code didn't choose. | Pull request review |
| `typescript-security-009` | `must` | Answer an unexpected failure with a status code and a fixed message, without the exception text, stack, or upstream response body. | A caller learns nothing about internal state or a secret from the error. | `vitest_test` and pull request review |
| `typescript-security-010` | `must` | Set `Cache-Control: no-store` on each response that contains data a caller had to authenticate to read. | No shared cache keeps a protected response for another caller. | `vitest_test` and pull request review |

**Retired IDs (never reused)**: none.

## How it's checked

Each repository's `//:gitleaks_history_test` scans every commit with its `.gitleaks.toml`, which meets `typescript-security-001`.
The `strictTypeChecked` preset of typescript-eslint, which every project's `eslint.config.mjs` extends, turns on `no-implied-eval`. That rule covers `new Function` and string timers but not a direct `eval` call, so reviewers check that case. The `eslint_test` target runs `eslint` with that flat configuration.
`factory/bazel-r2-cache` shows the input rules: `src/auth.ts` compares digests and refuses a token shared between roles, and `src/cache.ts` anchors each path and caps uploads.
Unit tests drive the handler with crafted paths, duplicate tokens, oversize bodies, and failing fakes, then assert the status and the absence of internal detail.
Reviewers check rules that cite pull request review against changed files and cite the rule ID in each finding.

## Exceptions

`typescript-security-007`: the two `fetch` calls in `factory/bazel-r2-cache/src/metrics.ts` predate this rule and have no deadline. Add one when you next change that file.
Otherwise this standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [TypeScript standard](typescript.md)
- [TypeScript service standard](typescript-service.md)
- [TypeScript layout and build standard](typescript-layout.md)
- [Web standard](web.md)
- [Security standard](security.md)
- [Go security standard](go-security.md)
