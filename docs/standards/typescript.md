---
type: Standard
id: typescript
practice: software-development
title: TypeScript standard
description: Keep TypeScript projects typed and reproducible.
status: active
owner: tools
updated: "2026-12-11"
---

# TypeScript standard

## Purpose

Keep TypeScript projects typed and reproducible.

## Scope

This standard applies to new TypeScript projects and changed handwritten TypeScript in existing projects. Use the build and layout rules in the companion standard for project changes.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `typescript-001` | `must` | Enable `strict`, `noUncheckedIndexedAccess`, `exactOptionalPropertyTypes`, `noImplicitOverride` and `noPropertyAccessFromIndexSignature` in the project configuration. | These flags expose absent values and accidental overrides in the compiler. [Compiler options](https://www.typescriptlang.org/tsconfig/) | Pull request review |
| `typescript-002` | `must` | Check each runtime against its own libraries and ambient types. | A Worker, browser, test runner, and Node expose different globals. [Compiler options](https://www.typescriptlang.org/tsconfig/#lib) | Pull request review |
| `typescript-003` | `must` | Use ECMAScript modules with `verbatimModuleSyntax` and explicit type imports. | The compiler and bundler agree on imports that exist at runtime. [Compiler options](https://www.typescriptlang.org/tsconfig/#verbatimModuleSyntax) | Pull request review |
| `typescript-004` | `must` | Use `moduleResolution: bundler`, an ECMAScript module target, `isolatedModules` and `noEmit` for Vite inputs. | Vite transforms files independently and leaves type checking to the compiler. [Vite](https://vite.dev/guide/features) | Pull request review |
| `typescript-005` | `must` | Match module resolution to the actual runtime for unbundled tools, using `NodeNext` for Node ECMAScript modules. | Runtime import rules can differ from bundler rules. [TypeScript](https://www.typescriptlang.org/docs/handbook/modules/reference.html) | Pull request review |
| `typescript-006` | `must` | Narrow external values from `unknown` before use. | Incoming data must pass runtime checks. [TypeScript](https://www.typescriptlang.org/docs/handbook/2/narrowing.html) | Pull request review |
| `typescript-007` | `must` | Handle or explicitly hand off each promise rejection. | A failed async operation needs an owner. [typescript-eslint](https://typescript-eslint.io/rules/no-floating-promises/) | Pull request review |
| `typescript-008` | `must` | Check handwritten TypeScript with ESLint flat config and typescript-eslint typed rules. | Typed lint catches unsafe values and promises. [typescript-eslint](https://typescript-eslint.io/getting-started/typed-linting/) | Pull request review |
| `typescript-009` | `must` | Format handwritten TypeScript with the pinned Biome formatter. | One formatter keeps diffs focused. [Biome](https://biomejs.dev/guides/formatter/) | Pull request review |

## How it's checked

Review the effective compiler settings and Bazel `tsc_test`, `eslint_test` and `biome_test` results. Use the editor project configuration for typed lint where it resolves in the sandbox. Keep generated files out of format and lint inputs and check their freshness at generation.

## Exceptions

This standard has no exceptions.

## Related

- [Standard for writing standards](standards.md)
- [TypeScript layout and build](typescript-layout.md)
- [TypeScript testing](typescript-testing.md)
- [Operator web standard](web.md)
- [Naming standard](naming.md)
- [Errors and exit codes for command-line tools](errors-and-exit-codes.md)
