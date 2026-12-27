---
type: Standard
id: typescript-boundaries
practice: software-development
title: TypeScript boundaries standard
description: Acyclic TypeScript modules with a declared public surface and no leaked test code.
status: active
owner: tools
updated: "2026-12-11"
---

# TypeScript boundaries standard

<!-- cspell:words depcruise knip -->

## Purpose

Use this standard to keep TypeScript imports acyclic and each package's exports explicit. Test code never reaches a production bundle.
Stable rule IDs (`typescript-boundaries-NNN`) let reviews, build briefs, and checks cite the same import contract as projects grow.

## Scope

This standard applies to any TypeScript or web project in this repository or in another first-party tbhb-dev repository.
It covers imports between modules of one project and between packages.
The [TypeScript layout standard](typescript-layout.md) covers where files live, and the [web standard](web.md) covers browser concerns.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `typescript-boundaries-001` | `must` | Keep a `.dependency-cruiser.cjs` at the project root that resolves imports through the project's `tsconfig.json` and stops at `node_modules`. | The check reads the same module graph as the compiler and ignores third-party internals. [dependency-cruiser](https://github.com/sverweij/dependency-cruiser/blob/main/doc/rules-reference.md) | `depcruise_test` and pull request review |
| `typescript-boundaries-002` | `must` | Forbid circular imports with a `no-circular` rule at `error` severity. | A cycle ties two modules together, so neither can change or load alone. [dependency-cruiser](https://github.com/sverweij/dependency-cruiser/blob/main/doc/rules-reference.md) | `depcruise_test` |
| `typescript-boundaries-003` | `must` | Forbid production modules from importing a test file or a test helper module, such as `*.test.ts` or `testing.ts`, with a `no-test-imports` rule. | Fakes and fixtures stay out of the production bundle. | `depcruise_test` |
| `typescript-boundaries-004` | `must` | Give each test helper module a filename that the test-import rule and the coverage and mutation excludes match by path. | One path pattern keeps the helper out of the bundle, the coverage count, and the mutation run alike. | Pull request review |
| `typescript-boundaries-005` | `must` | Import another package by its package name through the `exports` map in its `package.json`, never by a relative path into its folder. | Each package keeps one public surface that its owner reviews. [Node packages](https://nodejs.org/api/packages.html#package-entry-points) | Pull request review |
| `typescript-boundaries-006` | `must` | Declare each entry point in `knip.json` and remove each unused file, export, and dependency that the check reports. | An unused export widens the public surface, and an unused dependency adds audit and update work. [`knip`](https://knip.dev/overview/configuration) | `knip_test` |
| `typescript-boundaries-007` | `must` | Reach a remote API from browser or Worker code through a typed client generated from that API's contract, not through hand-written request shapes. | The compiler then rejects a call that the contract doesn't define. [openapi-fetch](https://openapi-ts.dev/openapi-fetch/) | `schema_diff_test` in the client package and pull request review |
| `typescript-boundaries-008` | `must` | Keep runtime-specific APIs, such as Worker bindings or DOM globals, in the entry module and pass plain values to the modules that contain the logic. | The logic then runs under Vitest in Node without a Worker or browser. | Pull request review |
| `typescript-boundaries-009` | `should` | Give each module one reason to change and export the smallest set of names its callers use. | A small export list keeps the import graph shallow and the `knip` report short. | `knip_test` and pull request review |

**Retired IDs (never reused)**: none.

## How it's checked

Each project declares `depcruise_test` and `knip_test` from the shared `@tbhb_rules_typescript` Bazel module. Both read the project's own configuration files.
See `factory/cache-server/handler` for the pattern. It defines `no-circular` and `no-test-imports`, and its `knip` entry is `src/cache.ts`.
The targets run `depcruise src --config .dependency-cruiser.cjs` and `knip`.
For a generated client, a diff test compares the stored types with a fresh render and fails on any difference. The `factory/bff-clients/typescript` package does this with `schema_diff_test`.
Reviewers check rules that cite pull request review against the changed imports and cite the rule ID in each finding.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [TypeScript standard](typescript.md)
- [TypeScript layout and build standard](typescript-layout.md)
- [TypeScript testing standard](typescript-testing.md)
- [Go boundaries standard](go-boundaries.md)
