---
type: Standard
id: typescript
practice: software-development
title: TypeScript standard
description: Strictly typed, linted, formatted, and reproducible TypeScript projects.
status: active
owner: tools
updated: "2026-12-11"
---

# TypeScript standard

<!-- cspell:words knip -->

## Purpose

Use this standard to keep TypeScript projects strictly typed, linted, formatted, and reproducible.
Stable rule IDs (`typescript-NNN`) let reviews, build briefs, and checks cite the same obligation as wording evolves.

## Scope

This standard applies to any TypeScript or web project in this repository or in another first-party tbhb-dev repository. New projects follow it from their first change, and existing projects come into line as their handwritten TypeScript changes.
Generated files, such as rendered client types or `wrangler types` output, follow their generator, and a freshness check covers them instead.
Companion pages cover the rest. See the [layout and build standard](typescript-layout.md) for project files and toolchains, and the [boundaries standard](typescript-boundaries.md) for imports.

This page has no command-line tool rules. First-party repositories write command-line tools in Go under the [Go command-line tool standard](go-cli.md), and TypeScript's Node code is build and test tooling for a web or Worker project.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `typescript-001` | `must` | Enable `strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`, `noImplicitOverride` and `noPropertyAccessFromIndexSignature` in the project configuration. | These flags expose absent values and accidental overrides in the compiler. [Compiler options](https://www.typescriptlang.org/tsconfig/) | `tsc_test` with the `@tbhb/tsconfig` base |
| `typescript-002` | `must` | Check each runtime against its own libraries and ambient types. | A Worker, browser, test runner, and Node expose different globals. [Compiler options](https://www.typescriptlang.org/tsconfig/#lib) | `tsc_test` with a `@tbhb/tsconfig` runtime overlay (`worker`, `browser`, or `node`) |
| `typescript-003` | `must` | Use ECMAScript modules with `verbatimModuleSyntax` and explicit type imports. | The compiler and bundler agree on imports that exist at runtime. [Compiler options](https://www.typescriptlang.org/tsconfig/#verbatimModuleSyntax) | Pull request review |
| `typescript-004` | `must` | Use `moduleResolution: bundler`, an ECMAScript module target, `isolatedModules` and `noEmit` for Vite inputs. | Vite transforms files independently and leaves type checking to the compiler. [Vite](https://vite.dev/guide/features) | Pull request review |
| `typescript-005` | `must` | Match module resolution to the actual runtime for unbundled tools, using `NodeNext` for Node ECMAScript modules. | Runtime import rules can differ from bundler rules. [TypeScript](https://www.typescriptlang.org/docs/handbook/modules/reference.html) | Pull request review |
| `typescript-006` | `must` | Narrow external values from `unknown` before use. | Incoming data must pass runtime checks. [TypeScript](https://www.typescriptlang.org/docs/handbook/2/narrowing.html) | Pull request review |
| `typescript-007` | `must` | Handle or explicitly hand off each promise rejection. | A failed async operation needs an owner. [typescript-eslint](https://typescript-eslint.io/rules/no-floating-promises/) | `eslint_test` (`no-floating-promises`) |
| `typescript-008` | `must` | Check handwritten TypeScript with ESLint flat config and typescript-eslint typed rules. | Typed lint catches unsafe values and promises. [typescript-eslint](https://typescript-eslint.io/getting-started/typed-linting/) | `eslint_test` |
| `typescript-009` | `must` | Format handwritten TypeScript with the pinned Biome formatter. | One formatter keeps diffs focused. [Biome](https://biomejs.dev/guides/formatter/) | `biome_test` |
| `typescript-010` | `must` | Extend typescript-eslint's `strictTypeChecked` configuration with type information from `projectService` or `project`, and turn type-checked rules off only for plain JavaScript configuration files. | The strict typed preset rejects `any` leaks, unsafe assignments, floating promises, and non-null assertions in one shared set. [Shared configs](https://typescript-eslint.io/users/configs/#strict-type-checked) | `eslint_test` |
| `typescript-011` | `must` | Suppress a compiler diagnostic only with `@ts-expect-error` followed by a reason, and a lint diagnostic only with a comment that cites the rule and gives a reason. | A reviewer sees why each check stops, and the compiler reports a stale `@ts-expect-error`. [`ban-ts-comment`](https://typescript-eslint.io/rules/ban-ts-comment/) | `eslint_test` (`ban-ts-comment`) and pull request review |
| `typescript-012` | `must` | Throw only `Error` instances or subclasses of `Error`. | A caller can read a message and a stack from every thrown value. [`only-throw-error`](https://typescript-eslint.io/rules/only-throw-error/) | `eslint_test` (`only-throw-error`) |
| `typescript-013` | `must` | Model a closed set of values as a string literal union or an `as const` tuple. | The compiler rejects a value outside the set, and the type erases to plain strings at runtime. [Literal types](https://www.typescriptlang.org/docs/handbook/2/everyday-types.html#literal-types) | Pull request review |
| `typescript-014` | `should` | Mark interface and object members `readonly` unless the code assigns them after construction. | The compiler rejects an accidental mutation of shared data. | Pull request review |
| `typescript-015` | `should` | Give each exported declaration a `/** ... */` doc comment that states what it does. | Editors show the comment at each use, and readers learn the contract without reading the body. [JSDoc reference](https://www.typescriptlang.org/docs/handbook/jsdoc-supported-types.html) | Pull request review |
| `typescript-016` | `must` | Start each TypeScript and JavaScript source file with the Apache-2.0 SPDX license line and the copyright notice. | Each file states its license, and the license check passes. [REUSE](https://reuse.software/spec-3.3/) | `reuse_test` and pull request review |

## How it's checked

Each project in every first-party tbhb-dev repository declares `tsc_test`, `eslint_test`, and `biome_test` from the shared `@tbhb_rules_typescript` Bazel module, which pins the compiler, typescript-eslint, and Biome. Review the effective compiler settings in `tsconfig.json`. Read the `eslint.config.mjs` too.
The targets run `tsc --noEmit`, `eslint`, and `biome ci` with the project's configuration files. A project's `tsconfig.json` extends `@tbhb/tsconfig/base.json`, or the `worker.json`, `browser.json`, or `node.json` overlay that adds its runtime's libraries and ambient types. The launcher links these configs into every check's tree. The Worker projects under `factory/` show a complete configuration that meets rules 001, 003, 004, and 010.
Use the editor project configuration for typed lint where it resolves in the sandbox. Keep generated files out of format and lint inputs, and check their freshness where they're generated.
Reviewers check the rules that cite pull request review against changed files and cite the rule ID in each finding.

## Exceptions

`typescript-001`: the `factory/web` configuration predates this standard and sets `strict` without the other four flags. Add them when you next change the project's TypeScript.
Otherwise this standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [TypeScript layout and build](typescript-layout.md)
- [TypeScript testing](typescript-testing.md)
- [TypeScript boundaries](typescript-boundaries.md)
- [TypeScript security](typescript-security.md)
- [TypeScript observability](typescript-observability.md)
- [TypeScript performance](typescript-performance.md)
- [TypeScript service](typescript-service.md)
- [Web standard](web.md)
- [Naming standard](naming.md)
- [Errors and exit codes for command-line tools](errors-and-exit-codes.md)
