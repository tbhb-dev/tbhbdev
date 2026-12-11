---
type: Standard
id: typescript-testing
practice: software-development
title: TypeScript testing standard
description: Check TypeScript behavior at the smallest boundary that can expose a failure.
status: active
owner: tools
updated: "2026-12-11"
---

# TypeScript testing standard

## Purpose

Check TypeScript behavior at the smallest boundary that can expose a failure.

## Scope

This standard applies to tests for TypeScript logic and web behavior.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `typescript-testing-001` | `must` | Cover changed pure logic and error cases with colocated Vitest unit tests. | Fast tests isolate domain behavior and edge cases. [Vitest](https://vitest.dev/guide/) | Pull request review |
| `typescript-testing-002` | `must` | Test changed component behavior through user-visible controls and their labels. | Tests follow how people use the interface. [Testing-Library](https://testing-library.com/docs/react-testing-library/intro/) | Pull request review |
| `typescript-testing-003` | `must` | Verify browser-specific behavior with pinned Playwright against the production build. | Real browsers exercise custom elements and focus as well as routing and headers. [Playwright](https://playwright.dev/docs/best-practices) | `//factory/web:playwright_test` |
| `typescript-testing-004` | `must` | Isolate each end-to-end test with deterministic local services or contract fixtures. | Reproducible tests avoid live accounts and shared state. [Playwright](https://playwright.dev/docs/best-practices) | Pull request review |
| `typescript-testing-005` | `must` | Test both approval success and rejection when changing the approval flow. | Rejection tests prove that the `BFF` requires approval proof. [WebAuthn](https://www.w3.org/TR/webauthn-3/) | Pull request review |
| `typescript-testing-006` | `must` | Check shared interactive component stories for accessibility violations. | Automated checks catch recurring defects near their source. [Storybook](https://storybook.js.org/docs/writing-tests/accessibility-testing) | Pull request review |

## How it's checked

Review Bazel `vitest_test` and browser results. Keep browser tests for direct navigation, session expiry, and critical workflows. Use a local `BFF` fixture for browser tests and separate `BFF` integration coverage for authorization. Keep Playwright traces on failure and match the runner version to the Bazel browser pin.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [TypeScript standard](typescript.md)
- [Operator web standard](web.md)
