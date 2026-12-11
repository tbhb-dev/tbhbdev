---
type: Standard
id: web
practice: software-development
title: Web standard
description: Accessible, fast, and safely served browser apps and static sites.
status: active
owner: tools
updated: "2026-12-11"
---

# Web standard

<!-- cspell:words fetchers nosniff -->

## Purpose

Use this standard for any page that a browser loads from a first-party build, whether an app, a static site, or a documentation or design site.
It covers accessibility, budgets, security headers, forms, routing, error display, assets, and browser support.
Stable rule IDs (`web-NNN`) let reviews and build briefs cite the same obligation as wording evolves.

## Scope

This standard applies to any web project in this repository or in another first-party tbhb-dev repository, including React apps, static sites that the shared static file server sends, Storybook, and documentation sites.
Rules that name React, React Router, or Radix apply to browser apps. A static site without client-side routing follows the rest.
An app whose browser code calls a same-origin backend for frontend also follows the [backend for frontend pattern](web-bff.md), which holds the session, token, and contract rules for that architecture. That pattern is one option, and an app without a backend follows this page alone.
Localization doesn't apply yet: every page here is in English, and no project offers a second language. A project that adds one amends this page first.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `web-001` | `must` | Build each React browser app with Vite and React Router Data Mode. | The route tree and data conventions fit a static deployment. [React-Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-002` | `must` | Keep an app's route definitions in `src/routes/`. | Readers find the whole navigation tree in one folder. [React-Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-003` | `must` | Keep an app's feature behavior in `src/features/`, outside route files. | Route files compose features instead of holding their logic. [React-Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-004` | `should` | Keep transient interaction state in the component that uses it. | One owner per value prevents drift. [React](https://react.dev/learn/choosing-the-state-structure) | Pull request review |
| `web-005` | `should` | Derive display values during render instead of storing them in state. | A derived value can't fall out of step with its source. [React](https://react.dev/learn/choosing-the-state-structure) | Pull request review |
| `web-006` | `should` | Put shareable view state, such as filters, sort order, and the selected page, in the URL. | A reader can share, bookmark, or reload the same view. [React-Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-007` | `must` | Load route data through route loaders. | Navigation, pending UI, and revalidation share one lifecycle. [React-Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-008` | `must` | Send route mutations through actions or fetchers. | Mutations trigger the same revalidation as navigation. [React-Router](https://reactrouter.com/how-to/fetchers) | Pull request review |
| `web-012` | `must` | Limit automatic retries to transient failures of idempotent reads. | A retried write can apply twice when the first outcome is unknown. [HTTP semantics](https://www.rfc-editor.org/rfc/rfc9110#section-9.2.2) | Pull request review |
| `web-013` | `must` | Use generated semantic CSS tokens for shared design values. | Components use the same design values across themes. [Design Tokens](https://www.designtokens.org/tr/2025.10/format/) | Pull request review |
| `web-014` | `should` | Use a shared component or a native control before building a new control. | Shared and native controls come with tested behavior and styles. [Radix](https://www.radix-ui.com/primitives/docs/overview/accessibility) | Pull request review |
| `web-015` | `should` | Build composite controls on Radix Primitives. | Radix supplies focus and keyboard behavior for complex controls. [Radix](https://www.radix-ui.com/primitives/docs/overview/accessibility) | Pull request review |
| `web-016` | `should` | Style features with CSS Modules. | Scoped class names stop a feature's styles from leaking. [Vite](https://vite.dev/guide/features) | Pull request review |
| `web-017` | `must` | Check changed pages and flows against `WCAG` 2.2 AA. | Keyboard and assistive technology users need access to each action. [`WCAG`](https://www.w3.org/TR/WCAG22/) | Pull request review |
| `web-019` | `must` | Set each session cookie as host-only, Secure, HttpOnly, and SameSite=Lax. | These attributes hide the session cookie from scripts and other hosts. [Browser session guidance](https://www.ietf.org/ietf-ftp/rfc/rfc10017.html) | Pull request review |
| `web-022` | `must` | Send an enforced content security policy with each production page. | Script and resource restrictions reduce exposure to injected content. [`CSP`](https://web.dev/articles/strict-csp) | Pull request review |
| `web-023` | `must` | Sanitize any rich untrusted markup before rendering it as HTML. | Rendering raw markup can execute content in the page's origin. [Web security guidance](https://cheatsheetseries.owasp.org/cheatsheets/Cross_Site_Scripting_Prevention_Cheat_Sheet.html) | Pull request review |
| `web-024` | `must` | Cap initial route assets at 200 KiB gzip JavaScript and 50 KiB gzip CSS. | The check fails when the entry route grows past its limit, before a release. [Performance-budgets](https://web.dev/articles/performance-budgets-101) | Pull request review |
| `web-025` | `should` | Track p75 `LCP` at 2.5 seconds, `INP` at 200 ms, and `CLS` at 0.1 or better when sample counts support it. | The metrics cover load, response, and layout stability. [Web-Vitals](https://web.dev/articles/defining-core-web-vitals-thresholds) | Pull request review |
| `web-026` | `must` | Send browser diagnostics through first-party intake with allowlisted fields. | Release and request correlation help locate failures while limiting collected data. [OpenTelemetry](https://opentelemetry.io/docs/languages/js/getting-started/browser/) | Pull request review |
| `web-028` | `should` | Lazy-load the UI for routes outside the entry screen. | Deferring route code reduces the initial download. [React Router](https://reactrouter.com/start/data/route-object) | Pull request review |
| `web-029` | `must` | Use one cache per server resource when adding shared caching. | Invalidation has one place to update after a mutation. [Query defaults](https://tanstack.com/query/latest/docs/framework/react/guides/important-defaults) | Pull request review |
| `web-031` | `must` | Enable React Hooks lint rules for React source. | Hook rules catch conditional calls and stale dependencies. [React Hooks lint](https://react.dev/reference/eslint-plugin-react-hooks) | Pull request review |
| `web-032` | `must` | Include `default-src 'self'`, `object-src 'none'`, `base-uri 'none'`, and `frame-ancestors 'none'` in each content security policy, and allow scripts by hash, never with `'unsafe-inline'`. | Another site can't frame the page, and an injected tag can't load a plugin, rewrite relative URLs, or run inline script. [Strict `CSP`](https://web.dev/articles/strict-csp) | Pull request review of the served headers |
| `web-033` | `must` | Send `X-Content-Type-Options: nosniff` and a `Referrer-Policy` of `strict-origin-when-cross-origin` or stricter with each response. | Browsers then trust the declared type and don't send a full URL to other origins. [`MDN` headers](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers/X-Content-Type-Options) | Pull request review of the served headers |
| `web-034` | `must` | Publish a web project as its build output directory alone, with no server code in the project. | The shared static file server can send any project the same way, and a service with its own standard handles each request that needs code. | Pull request review |
| `web-035` | `should` | Send content-hashed assets with a long `max-age` and `immutable`, and send HTML and version files with `no-cache`. | Browsers keep assets until their name changes and pick up a new release on the next load. [HTTP caching](https://web.dev/articles/http-cache) | Pull request review of the served headers |
| `web-036` | `must` | Submit each user action through a `<form>` element, a React Router `Form`, or a fetcher, with a label for each field. | Native forms give keyboard submission and accessible names, and a static page's form still works before scripts load. [Forms](https://react.dev/reference/react-dom/components/form) | Pull request review |
| `web-037` | `must` | Give each route with a loader a pending state marked `role="status"` and an error element that states what failed and what to do next. | Users can tell a load in progress from a failure, and screen readers announce both. [Error boundaries](https://reactrouter.com/how-to/error-boundary) | Pull request review |
| `web-038` | `must` | Show the request ID from a failed response in the error text when the server sends one, and never show a stack, a raw response body, or a credential. | Support can find the trace, and the page doesn't reveal internal details. | Pull request review |
| `web-039` | `should` | Keep Vite's default `build.target` unless the project README lists the browsers that need another target. | The default covers the widely available baseline, and a departure records who needs it. [Browser support](https://vite.dev/guide/build#browser-compatibility) | Pull request review |
| `web-040` | `must` | Set `lang` on the `html` element and a unique `title` on each page. | Screen readers pick the right voice, and tabs and history show each page's name. [`WCAG` 3.1.1](https://www.w3.org/WAI/WCAG22/Understanding/language-of-page) | Pull request review |

**Retired IDs (never reused)**: `web-009`, `web-010`, `web-011`, `web-018`, `web-020`, `web-021`, `web-027`, and `web-030`. Each moved to the [backend for frontend pattern](web-bff.md). The rules `web-bff-001` to `web-bff-008` keep their obligations, in that order.

## How it's checked

Review the production build, the route byte report, and the browser tests. Check empty, pending, denied, and recovery states.
Review keyboard and screen reader evidence. Fetch the built app or site through the server that sends it in production, then read the response headers for rules 022, 032, 033, and 035.
`vite_build` and `eslint_test` come from the shared `@tbhb_rules_typescript` Bazel module, and browser tests use the Chromium pinned by `@tbhb_rules_playwright`. They run `vite build`, `eslint`, and Playwright.
Sample vitals with route templates and release IDs, and correlate unexpected errors through safe request IDs. Follow the shared observability and security standards for data handling.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [Backend for frontend pattern](web-bff.md)
- [TypeScript standard](typescript.md)
- [TypeScript layout and build](typescript-layout.md)
- [TypeScript testing](typescript-testing.md)
- [TypeScript performance](typescript-performance.md)
- [Observability standard](observability.md)
- [Security standard](security.md)
- [Time standard](time.md)
