---
type: Standard
id: web
practice: software-development
title: Operator web standard
description: Build a static operator interface with a same-origin Go backend for frontend.
status: active
owner: tools
updated: "2026-12-11"
---

# Operator web standard

## Purpose

Build a static operator interface with a same-origin Go backend for frontend.

## Scope

This standard applies to the operator web app and its browser-facing Go `BFF` contract.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `web-001` | `must` | Build the React app with Vite and React Router Data Mode. | The route tree and data conventions fit a static deployment. [React-Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-002` | `must` | Keep route definitions in `src/routes/`. | Readers find the whole navigation tree in one folder. [React-Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-003` | `must` | Keep feature behavior in `src/features/`, outside route files. | Route files compose features instead of holding their logic. [React-Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-004` | `should` | Keep transient interaction state in the component that uses it. | One owner per value prevents drift. [React](https://react.dev/learn/choosing-the-state-structure) | Pull request review |
| `web-005` | `should` | Derive display values during render instead of storing them in state. | A derived value can't fall out of step with its source. [React](https://react.dev/learn/choosing-the-state-structure) | Pull request review |
| `web-006` | `should` | Put shareable filters in the URL. | An operator can share or reload a filtered view. [React-Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-007` | `must` | Load route data through route loaders. | Navigation, pending UI, and revalidation share one lifecycle. [React-Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-008` | `must` | Send route mutations through actions or fetchers. | Mutations trigger the same revalidation as navigation. [React-Router](https://reactrouter.com/how-to/fetchers) | Pull request review |
| `web-009` | `must` | Generate the browser contract types from the `BFF` OpenAPI document. | One contract keeps paths and payloads aligned. [OpenAPI-TypeScript](https://openapi-ts.dev/cli) | Pull request review |
| `web-010` | `must` | Route browser API calls through the generated types and one same-origin `openapi-fetch` client factory. | A shared client applies the same request policy to each call. [openapi-fetch](https://openapi-ts.dev/openapi-fetch/) | Pull request review |
| `web-011` | `must` | Render contract-defined errors with safe text and a request ID when available. | Operators can act on failures and support can find a trace. [Problem Details](https://www.rfc-editor.org/rfc/rfc9457) | Pull request review |
| `web-012` | `must` | Limit automatic retries to transient idempotent reads. | Approval retries can duplicate a change when the first outcome is unknown. [HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110#section-9.2.2) | Pull request review |
| `web-013` | `must` | Use generated semantic CSS tokens for shared design values. | Components use the same design values across themes. [Design Tokens](https://www.designtokens.org/tr/2025.10/format/) | Pull request review |
| `web-014` | `should` | Use a shared component or a native control before building a new control. | Shared and native controls come with tested behavior and styles. [Radix](https://www.radix-ui.com/primitives/docs/overview/accessibility) | Pull request review |
| `web-015` | `should` | Build composite controls on Radix Primitives. | Radix supplies focus and keyboard behavior for complex controls. [Radix](https://www.radix-ui.com/primitives/docs/overview/accessibility) | Pull request review |
| `web-016` | `should` | Style features with CSS Modules. | Scoped class names stop a feature's styles from leaking. [Vite](https://vite.dev/guide/features) | Pull request review |
| `web-017` | `must` | Check changed flows against `WCAG` 2.2 AA. | Keyboard and assistive technology users need access to each action. [`WCAG`](https://www.w3.org/TR/WCAG22/) | Pull request review |
| `web-018` | `must` | Keep OAuth and API tokens in the `BFF` and never send them to the browser. | The `BFF` keeps upstream credentials away from browser code. [Browser session guidance](https://www.ietf.org/ietf-ftp/rfc/rfc10017.html) | Pull request review |
| `web-019` | `must` | Set the session cookie as host-only, Secure, HttpOnly, and SameSite=Lax. | These attributes hide the session cookie from scripts and other hosts. [Browser session guidance](https://www.ietf.org/ietf-ftp/rfc/rfc10017.html) | Pull request review |
| `web-020` | `must` | Require origin and session-bound `CSRF` checks on unsafe `BFF` requests. | Cookie authentication needs a separate request-origin defense. [Web security guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Request_Forgery_Prevention_Cheat_Sheet.html) | Pull request review |
| `web-021` | `must` | Verify passkey presence at the `BFF` for each operator approval. | The server verifies proof at the point that grants authority. [WebAuthn](https://www.w3.org/TR/webauthn-3/) | Pull request review |
| `web-022` | `must` | Send an enforced content security policy with the production app. | Script and resource restrictions reduce exposure to injected content. [`CSP`](https://web.dev/articles/strict-csp) | Pull request review |
| `web-023` | `must` | Sanitize any rich untrusted markup before rendering it as HTML. | Rendering raw markup can execute content in the app origin. [Web security guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Scripting_Prevention_Cheat_Sheet.html) | Pull request review |
| `web-024` | `must` | Cap initial route assets at 200 KiB gzip JavaScript and 50 KiB gzip CSS. | The check fails when the entry route grows past its limit, before a release. [Performance-budgets](https://web.dev/articles/performance-budgets-101) | Pull request review |
| `web-025` | `should` | Track p75 `LCP` at 2.5 seconds, `INP` at 200 ms, and `CLS` at 0.1 or better when sample counts support it. | The metrics cover load, response, and layout stability. [Web-Vitals](https://web.dev/articles/defining-core-web-vitals-thresholds) | Pull request review |
| `web-026` | `must` | Send browser diagnostics through first-party intake with allowlisted fields. | Release and request correlation help locate failures while limiting collected data. [OpenTelemetry](https://opentelemetry.io/docs/languages/js/getting-started/browser/) | Pull request review |
| `web-027` | `must` | Clear protected UI data when the session ends. | The next session starts without data from the previous operator. [Browser session guidance](https://www.ietf.org/ietf-ftp/rfc/rfc10017.html) | Pull request review |
| `web-028` | `should` | Lazy-load the UI for routes outside the entry screen. | Deferring route code reduces the initial download. [React Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-029` | `must` | Use one cache per server resource when adding shared caching. | Invalidation has one place to update after a mutation. [Query defaults](https://tanstack.com/query/latest/docs/framework/react/guides/important-defaults) | Pull request review |
| `web-030` | `must` | Keep the operator web app reachable only from the approved private network. | Operator controls have a restricted audience. [Security standard](security.md) | Pull request review |
| `web-031` | `must` | Enable React Hooks lint rules for React source. | Hook rules catch conditional calls and stale dependencies. [React Hooks lint](https://react.dev/reference/eslint-plugin-react-hooks) | Pull request review |

## How it's checked

Check generated-client freshness with a Bazel diff. Review the client diff, production build, route byte report, and browser tests. Check empty, pending, denied, session-expired and recovery states. Review keyboard and screen reader evidence and `CSP` headers on the built app. Sample vitals with route templates and release IDs, and correlate unexpected errors using safe request IDs. Follow the shared observability and security standards for data handling.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [TypeScript standard](typescript.md)
- [TypeScript layout and build](typescript-layout.md)
- [TypeScript testing](typescript-testing.md)
- [Observability standard](observability.md)
- [Security standard](security.md)
- [Time standard](time.md)
