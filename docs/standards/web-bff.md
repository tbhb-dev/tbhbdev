---
type: Standard
id: web-bff
practice: software-development
title: Browser apps with a same-origin backend for frontend
description: Session, token, contract, and error rules for a browser app whose server calls go through a same-origin backend for frontend.
status: active
owner: tools
updated: "2026-12-11"
---

# Browser apps with a same-origin backend for frontend

<!-- cspell:words fetchers -->

## Purpose

Use this pattern standard when a browser app makes its server calls through a backend for frontend (`BFF`) on the app's own origin.
The `BFF` stores the session and every upstream credential. Browser code gets a typed client and a cookie.
Stable rule IDs (`web-bff-NNN`) let reviews and build briefs cite the same obligation as wording evolves.

## Scope

This standard applies to any web project in this repository or in another first-party tbhb-dev repository that uses this pattern, together with the `BFF` contract that its browser code calls. It adds to the [web standard](web.md), which still applies in full.
It's one architecture, not the default. A static site doesn't follow this page, and neither does an app without its own backend.
In tbhbdev, `factory/web` and its Go `BFF` in `factory/bff` follow it, and its operator approvals serve as examples below. See the [Go service standard](go-service.md) for the `BFF` process itself.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `web-bff-001` | `must` | Generate the browser contract types from the `BFF` OpenAPI document. | One contract keeps paths and payloads aligned. Formerly `web-009`. [OpenAPI-TypeScript](https://openapi-ts.dev/cli) | `schema_diff_test` in the client package |
| `web-bff-002` | `must` | Route browser API calls through the generated types and one same-origin `openapi-fetch` client factory. | A shared client applies the same request policy to each call. Formerly `web-010`. [openapi-fetch](https://openapi-ts.dev/openapi-fetch/) | Pull request review |
| `web-bff-003` | `must` | Render contract-defined errors with safe text and a request ID when available. | Users can act on failures, and support can find a trace. Formerly `web-011`. [Problem Details](https://www.rfc-editor.org/rfc/rfc9457) | Pull request review |
| `web-bff-004` | `must` | Keep OAuth and API tokens in the `BFF` and never send them to the browser. | The `BFF` keeps upstream credentials away from browser code. Formerly `web-018`. [Browser session guidance](https://www.ietf.org/ietf-ftp/rfc/rfc10017.html) | Pull request review |
| `web-bff-005` | `must` | Require origin and session-bound `CSRF` checks on unsafe `BFF` requests. | Cookie authentication needs a separate request-origin defense. Formerly `web-020`. [Web security guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Request_Forgery_Prevention_Cheat_Sheet.html) | Pull request review |
| `web-bff-006` | `must` | Verify passkey presence at the `BFF` for each approval that the app's design requires, such as an operator approval. | The server verifies proof at the point that grants authority. Formerly `web-021`. [WebAuthn](https://www.w3.org/TR/webauthn-3/) | Pull request review |
| `web-bff-007` | `must` | Clear protected UI data when the session ends. | The next session starts without data from the previous user. Formerly `web-027`. [Browser session guidance](https://www.ietf.org/ietf-ftp/rfc/rfc10017.html) | Pull request review |
| `web-bff-008` | `must` | Keep an app whose design restricts its audience reachable only from the network that design approves, as the operator app is from the private network. | Restricted controls have a restricted audience. Formerly `web-030`. [Security standard](security.md) | Pull request review |
| `web-bff-009` | `must` | Serve the `BFF` on the app's origin under fixed path prefixes, such as `/auth/` and `/api/v1/`. | The session cookie can be host-only, and the browser doesn't need a cross-origin request policy. | Pull request review |
| `web-bff-010` | `must` | In the client adapter, turn a 401 response into a sign-in prompt and a 403 into a denial message. Turn a 409 into a refresh of the stale view, and make a 429 wait as `Retry-After` says. | Every route shows the same next step for the same failure. [HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110#name-status-codes) | `vitest_test` and pull request review |
| `web-bff-011` | `must` | Refetch the affected state before offering another try after a write whose outcome is unknown, such as a network failure after the request left the browser. | The user doesn't repeat a change that the `BFF` already applied. | Pull request review |
| `web-bff-012` | `must` | Verify the OAuth `state` value and the `PKCE` verifier in the `BFF` callback before creating a session. | A forged or replayed callback can't sign a user in. [OAuth security](https://www.rfc-editor.org/rfc/rfc9700) | Pull request review |
| `web-bff-013` | `must` | Test both approval success and rejection when changing the approval flow. | Rejection tests prove that the `BFF` requires approval proof. Formerly `typescript-testing-005`. [WebAuthn](https://www.w3.org/TR/webauthn-3/) | Pull request review |

**Retired IDs (never reused)**: none.

## How it's checked

A Bazel diff test compares the stored client types with a fresh render from the contract. `factory/bff-clients/typescript:schema_diff_test` runs `openapi-typescript` and fails on a diff.
Review the client diff with the contract change. Browser tests run against a local fixture of the `BFF`, and the `BFF`'s own tests cover authorization, `CSRF`, the OAuth callback, and passkey checks.
Check signed-out, denied, session-expired, and recovery states in the browser. Review the network panel or a browser test trace for any token in a response to the page.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Web standard](web.md)
- [TypeScript boundaries standard](typescript-boundaries.md)
- [TypeScript testing standard](typescript-testing.md)
- [Go service standard](go-service.md)
- [Security standard](security.md)
