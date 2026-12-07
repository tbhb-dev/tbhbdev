---
type: Design Appendix
title: Custom lint rules
description: Check live Go symbols during compilation and source patterns in a cached test.
tags: [cli, go, bazel, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Custom lint rules

[Design overview](README.md)

<!-- cspell:words analysistest forbidigo ruleguard -->

This section belongs in the Go standard (S1). Tool behavior marked [V] has a recorded research result. Rule selection and placement are house decisions [J]. Snippet-only [S] and unverified [U] integration details need a check against the repository's pins before adoption.

## Type-aware rules

Use `golang.org/x/tools/go/analysis` when a rule depends on which function or type a name denotes. Keep the Go package under `tools/lint`, export `Analyzer`, and register its library in root `nogo(vet = True)`. Resolve calls through `pass.TypesInfo` and report at the offending expression. Track config by analyzer name with explicit file scopes. Use only declared inputs. `Nogo` checks affected packages as they compile and reuses Bazel results. Each analyzer also has its own cached `go_test`. [V] [Analysis API](https://pkg.go.dev/golang.org/x/tools/go/analysis) · [`nogo`](https://github.com/bazel-contrib/rules_go/blob/master/go/nogo.rst)

**T7a. environment reads.** Start with the config module and the new command-line tool and x packages. Allow process lookups only in the designated loader or protocol boundary. There require a generated binding or a closed generated lookup table. Catch aliases, dot imports and function-value escapes of the OS lookup functions. Cover bulk enumeration too. Use go-arch-lint and `forbidigo` for the existing config model import and IO bans. This analyzer adds the name and ownership check. [Registry](D-environment.md)

Place positive and negative input packages in the rule's `testdata/src`. Use `analysistest.Run` with `// want` diagnostics. Accept a registered lookup and an unrelated local method named `Getenv`. Reject a misspelled literal, unknown constant, alias, runtime key and a lookup from a domain package. Compare suggested edits to golden files with `RunWithSuggestedFixes` when the rule offers a fix. Compile one violating target through `nogo` to prove registration and scope. This first rule needs only same-package information. Check cross-package fact propagation with a fixture before depending on it. [V] [Analyzer test harness](https://pkg.go.dev/golang.org/x/tools/go/analysis/analysistest)

## Syntactic rules

**T7b. golden updates.** Use ast-grep on Go test sources for the literal declarations of the golden `update` switch. Reject `flag.Bool("update", true, …)` and `flag.BoolVar(…, "update", true, …)`. Accept the false default and unrelated flag names. These are source patterns with a deliberately narrow scope. S2 also requires review of custom update helpers. [Testing rules](M-test-doubles-and-models.md)

Put `sgconfig.yml`, the Go rule and its cases under `lib/rules/lint/ast_grep/rules/go_golden_update/`. Load `ast_grep_test` for the fixtures and `ast_grep_lint` for declared Go test sources from `@tbhb_rules//lint:defs.bzl`. Wrap the clean scan in `sh_test` as in `factory/cli/BUILD.bazel`. Both rules supply the existing ast-grep tool at `b2ead4cb51fb`. A diagnostic or failing fixture fails the cached Bazel test. Use type analysis for a policy that must recognize aliases or distinguish identically spelled symbols. [V] [ast-grep tests](https://ast-grep.github.io/guide/test-rule.html) · [Type limitations](https://ast-grep.github.io/advanced/faq.html)

## golangci-lint and `ruleguard`

Main already runs per-package golangci-lint (`factory/agent-capacity/BUILD.bazel` and its `.golangci.yml`). Keep that check. `Ruleguard`'s Go domain-specific language supports patterns with type filters [V]. Defer it for these two rule sets [J]. Registry ownership needs a typed analyzer and the golden rule needs only syntax. Adding `ruleguard` now would give the repo a third place to configure and test the same policies. Reconsider for a family of small type-filtered patterns if the pinned `golangci` check can consume their declared rule files. No custom `golangci` binary needs a check for bootstrap. The research didn't verify its module-plugin integration [U]. [`Ruleguard`](https://github.com/quasilyte/go-ruleguard) · [Issue list](H-bootstrap-tooling.md)
