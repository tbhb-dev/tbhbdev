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

<!-- cspell:words istanbul miniflare stryker workerd -->

## Purpose

Use this standard to check TypeScript behavior at the smallest boundary that can expose a failure, and to make each failure reproducible.
Stable rule IDs (`typescript-testing-NNN`) let reviews and build briefs cite the same obligation as wording evolves.

## Scope

This standard applies to tests in any TypeScript or web project in this repository or in another first-party tbhb-dev repository: unit tests, Worker handler tests, end-to-end checks, and browser tests.
The approval flow test moved to the [backend for frontend pattern](web-bff.md), the only pattern with approvals.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `typescript-testing-001` | `must` | Cover changed pure logic and error cases with colocated Vitest unit tests. | Fast tests isolate domain behavior and edge cases. [Vitest](https://vitest.dev/guide/) | Pull request review |
| `typescript-testing-002` | `must` | Test changed component behavior through user-visible controls and their labels. | Tests follow how people use the interface. [Testing-Library](https://testing-library.com/docs/react-testing-library/intro/) | Pull request review |
| `typescript-testing-003` | `must` | Verify browser-specific behavior with pinned Playwright against the production build. | Real browsers exercise custom elements and focus as well as routing and headers. [Playwright](https://playwright.dev/docs/best-practices) | `//factory/web:playwright_test` |
| `typescript-testing-004` | `must` | Isolate each end-to-end test with deterministic local services or contract fixtures. | Reproducible tests avoid live accounts and shared state. [Playwright](https://playwright.dev/docs/best-practices) | Pull request review |
| `typescript-testing-006` | `must` | Check shared interactive component stories for accessibility violations. | Automated checks catch recurring defects near their source. [Storybook](https://storybook.js.org/docs/writing-tests/accessibility-testing) | Pull request review |
| `typescript-testing-007` | `must` | Run unit tests with 100% branch, line, function, and statement coverage, and exclude only test files and test helper modules from the measured set. | Every branch of the source runs in a test, and an exclusion can't hide production code. | `vitest_test` (the shared launcher sets the 100% floor) |
| `typescript-testing-008` | `must` | Run a test that needs the Worker runtime under `@cloudflare/vitest-plugin` with Istanbul coverage. | V8 coverage can't see into `workerd`, so only Istanbul measures code that runs there. [Workers Vitest integration](https://developers.cloudflare.com/workers/testing/vitest-integration/) | `vitest_test` with `workers = True` |
| `typescript-testing-009` | `must` | Report the mutation score in main CI with `thresholds.break` set to `null`. | Reviewers see the score, and a low score doesn't block a merge. | `stryker_test` and pull request review |
| `typescript-testing-010` | `must` | Fake a runtime binding or client with an object typed as `Pick` of the members the code uses, or as a small interface that the consumer declares. | a narrow fake breaks when the code starts to use a new member, and a reader sees every member it fakes. | `tsc_test` and pull request review |
| `typescript-testing-011` | `must` | Assert on the response, the returned value, or the fake's stored state, and assert calls on a fake only where the contract requires the call. | A refactor that keeps the behavior keeps its tests passing. | Pull request review |
| `typescript-testing-012` | `must` | Use one check module for both the local end-to-end test of a Worker's handler sources and its pre-deploy and post-deploy checks. | The checks that gate a deploy are the same checks that ran in the pull request. | The project's `e2e` `check_test` and pull request review |
| `typescript-testing-013` | `must` | Restore every stubbed global, module mock, and spy after each test. | One test's fake can't change the result of the next. [Vitest mocking](https://vitest.dev/guide/mocking) | Pull request review |
| `typescript-testing-014` | `must` | Check a generated client against its contract with a diff test that fails when the stored output differs from a fresh render. | A contract change can't reach callers through stale types. | `schema_diff_test` |

**Retired IDs (never reused)**: `typescript-testing-005`, which moved to `web-bff-013` with the same obligation.

## How it's checked

`vitest_test` and `stryker_test` come from the shared `@tbhb_rules_typescript` Bazel module. The `vitest_test` launcher sets the 100% coverage floor over any value in the project's configuration and fails a run in which no test ran.
`vitest_test` runs `vitest run --coverage` with all four thresholds at 100, and `stryker_test` runs `stryker run` in a scheduled or report-only job.
Keep browser tests for direct navigation, session expiry, and critical workflows. Run them on the built `dist` with the Chromium pinned by `@tbhb_rules_playwright`, as `factory/web` does, and keep Playwright traces on failure.
For an app with a backend for frontend, use a local fixture of that backend in browser tests, and keep its authorization tests in the backend's own suite.
`factory/bazel-r2-cache/e2e` shows rule 012. Its `check.mjs` runs locally against the handler sources in `check_test`. `factory/cache-server` runs the same file against its Node server.

## Exceptions

`typescript-testing-009`: the `stryker.config.mjs` files of `factory/bazel-r2-cache` and `factory/go-vanity` came in with their imports and set `thresholds.break` to 100. Change each to `null` when you next change the project.
Otherwise this standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [TypeScript standard](typescript.md)
- [Web standard](web.md)
- [TypeScript boundaries standard](typescript-boundaries.md)
- [TypeScript service standard](typescript-service.md)
