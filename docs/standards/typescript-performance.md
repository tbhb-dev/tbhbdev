---
type: Standard
id: typescript-performance
practice: software-development
title: TypeScript performance standard
description: Byte budgets for TypeScript bundles, measured on production builds and changed only with evidence.
status: active
owner: tools
updated: "2026-12-11"
---

# TypeScript performance standard

<!-- cspell:words gzip -->

## Purpose

Use this standard to cap the bytes that TypeScript bundles send and to change a performance budget only with evidence.
Stable rule IDs (`typescript-performance-NNN`) let reviews and checks cite the same obligation as wording evolves.

## Scope

This standard applies to any TypeScript or web project in this repository or in another first-party tbhb-dev repository. It covers browser bundles, Worker bundles, and the cost of their checks.
The [web standard](web.md) sets the initial route limits (`web-024`), the field vitals targets (`web-025`), and lazy route loading (`web-028`). This page says how authors measure and change those budgets and any new ones.
Timing budgets for a long-running process don't apply, because no first-party TypeScript program runs as one. See the [TypeScript service standard](typescript-service.md).

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `typescript-performance-001` | `must` | List each budget in the Budgets table with its input, its limit, and the job that enforces it. | A reader can find what a budget measures and how much it allows. The row also lists the job that fails. | Pull request review |
| `typescript-performance-002` | `must` | Measure a byte budget on a clean production build from declared inputs. Use the pinned bundler and fixed compression settings. | A count from a development build or another tool version doesn't describe the asset that users download. | Pull request review |
| `typescript-performance-003` | `must` | Change a budget's limit in a reviewed pull request that shows the measurement before and after. | A reviewer can see what the change allows. | Pull request review |
| `typescript-performance-004` | `must` | Gate a deterministic budget, such as a byte count, on pull requests with an affected and cached Bazel test. | The pull request that breaks a budget fails, and unchanged projects don't rerun. | Pull request review until the bundle check merges |
| `typescript-performance-005` | `must` | Never gate a pull request on a wall-clock timing. | A gate must give the same result on a rerun. | Pull request review |
| `typescript-performance-006` | `must` | Import a library through its narrowest published entry point, such as one Radix primitive package or one component subpath. | The bundler includes only the modules that the route uses. | Pull request review |
| `typescript-performance-007` | `must` | Tag a Bazel test that runs parallel workers with `cpu:N`, where `N` matches the concurrency in its configuration. | The scheduler reserves the CPUs the test uses, so parallel tests don't starve each other. | Pull request review |
| `typescript-performance-008` | `should` | Start independent outbound calls in one handler together with `Promise.all`. | The handler waits for the slowest call once instead of for the sum of all calls. | Pull request review |
| `typescript-performance-009` | `should` | Explain a budget regression with the bundler's per-chunk size report. | A reviewer can see which module added the bytes. | Pull request review |

### Budgets

Each limit is an initial value. A reviewed pull request can change it under `typescript-performance-003`.

| Budget | Input | Limit | Job |
| --- | --- | --- | --- |
| Initial route assets | Unique JavaScript and CSS that the entry route loads in the production Vite build, compressed with gzip. | 200 KiB JavaScript and 50 KiB CSS, as `web-024` states. | Affected Bazel bundle test, planned in the TypeScript CI checks issue. Until then, pull request review of the build output. |
| Worker script size | The bundle that `worker_bundle` produces for each environment. | The Workers platform limit for the account's plan. | `worker_deploy`, which fails an upload past the limit. |

**Retired IDs (never reused)**: none.

## How it's checked

Reviewers check each budget row against `typescript-performance-001` and each change against `typescript-performance-003`, citing the rule ID in each finding. Review is the gate for now.
After `vite build`, Vite prints each emitted chunk with its raw and gzip size. Read that output for a web change.
When the bundle test exists, replace the review entry in `typescript-performance-004` with the test target.
`factory/cache-server/handler/BUILD.bazel` tags `stryker_test` with `cpu:2` because its configuration sets a concurrency of 2.
`web.md` lists the field vitals, which stay diagnostic while sample counts are small.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [TypeScript standard](typescript.md)
- [Web standard](web.md)
- [TypeScript service standard](typescript-service.md)
- [Go performance standard](go-performance.md)
- [Efficiency standard](efficiency.md)
