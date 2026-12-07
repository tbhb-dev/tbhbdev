---
type: Design Appendix
title: Package boundaries
description: Check every allowed package edge from the first pull request.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Package boundaries

[Design overview](README.md)

<!-- cspell:words cmdutil forbidigo koanf mapstructure stdlib -->

## Four layers

| Layer in `factory/cli` | May do | Example |
| --- | --- | --- |
| `internal/cmd` | Register children or translate flags to a typed request and a typed result to a writer. | `repo/view` calls `domain/repo.View`. It receives a reader interface. |
| `internal/domain` | Own policies, requests, results, errors and the smallest interfaces a use case consumes. | A loop takes state plus event and returns state plus effects. It can still run when Temporal supplies the events. |
| `internal/adapters` | Use those interfaces for config, GitHub, Git, quota, processes, and files. | Only the GitHub adapter knows the `go-github` types. A process runner comes from the constructor where needed. |
| `internal/cli` and `cmd/tbhbdev-next` | The former owns invocation IO, binding the x/output renderer, error mapping, and the bounded Factory. Only main constructs adapters and wires them to domain operations. | The Factory contains IO, build info, logger, and named lazy providers. Domain packages can't receive it. |

## Why enforce these edges

Measured on `gh` `a2e5290`, counting non-test Go files once per import or use. Apply the same edge checks to tests. Python analogues include `factory/cli/src/tbhbdev/pull_request/sizing.py` and `agent/driver/decisions/prompt.py` at `e8a55449e`.

| `gh` practice | Source and measure | What fails here |
| --- | --- | --- |
| Commands reach across namespaces. | 11 issue files import `pkg/cmd/pr/shared`. Release files import attestation packages, including `pkg/cmd/release/shared/attestation.go`. `pkg/cmd/extension/browse/rg.go` imports repo/view. | Give each leaf its own component. Its allowlist includes only its domain and command-line tool services. Only namespace constructors register their own children. |
| Transport reaches the terminal. | 178 files import `api`, 167 in `pkg/cmd`. `api/http_client.go` imports `IOStreams`. | Deny leaf → adapter, domain → adapter and adapter → command-line tool. Inject readers, never an HTTP client in a leaf. |
| The Factory grows with its callers. | `pkg/cmdutil/factory.go` declares 17 fields. Four supply HTTP clients. 138 command files read `f.HttpClient`. | Reject command packages in the domain graph and adapters in Factory. Keep named providers in main. Review every added Factory field against its actual leaf consumer. |
| No import-policy gate in the checkout. | `gh`'s `.golangci.yml` contains no `depguard` or `forbidigo` rule. Its tree has no go-arch-lint config. | Run arch lint and domain lint as cached Bazel tests. An unclassified new package or a forbidden edge fails CI. |

## Module configuration in the first Go PR

Install a separate `.go-arch-lint.yml` in each module. The command-line skeleton below has only an empty main and a domain package declaration. Mirror the v3 shape of `lib/rules/go/e2e/smoke/.go-arch-lint.yml` at `ec917d3c48cf`. The runner in `lib/rules/go/private/go_arch_lint.sh.tpl` requires a Go source and an explicit `deepScan: false` line. Each package component requires a nonempty dependency list. A self edge for one package permits imports within that package.

```yaml
version: 3
allow:
  depOnAnyVendor: false
  deepScan: false
components:
  main: {in: cmd/tbhbdev-next}
  repo: {in: internal/domain/repo}
deps:
  main: {mayDependOn: [main, repo]}
  repo: {mayDependOn: [repo]}
```

Use this complete first-PR policy for `factory/config/.go-arch-lint.yml`.

```yaml
version: 3
allow:
  depOnAnyVendor: false
  deepScan: false
components:
  config: {in: "."}
deps:
  config: {mayDependOn: [config]}
```

Use this policy for `factory/x/.go-arch-lint.yml`. The package declaration at the root establishes ownership before any experimental API becomes available.

```yaml
version: 3
allow:
  depOnAnyVendor: false
  deepScan: false
components:
  x: {in: "."}
deps:
  x: {mayDependOn: [x]}
```

The pinned go-arch-lint 1.19.3 accepted these three minimal modules and rejected an unlisted vendor import in each. Repeat in each module with `go-arch-lint check --project-path . --arch-file .go-arch-lint.yml --output-color=false` before and after adding the forbidden import. The tool pin is in `lib/rules/go/private/tools.bzl` at `ec917d3c48cf`. Give each new public x package a distinct entry. Config and x have no edge to the command-line tool. List all package, binary and test targets in each arch test's `srcs` so an unreachable package still appears in the check. Compare the list with Gazelle's Go targets. See `lib/rules/go/private/go_arch_lint.bzl` at `ec917d3c48cf`. [Module direction](K-experimental-packages.md)

Extend the lists in the same PR as each new package. List exact directories for root, repo, config, version/view, config/show, config/check and repo/view. Root may import the three namespaces and command-line tool wiring. Each namespace may import its own leaves and command-line tool wiring. Each leaf may import command-line tool wiring and its domain. Main may import root, command-line tool wiring, adapters, and their domain types. command-line tool wiring may import domain types. An adapter may import its domain and explicitly named support packages. The command-line tool imports named public x packages and, after graduation, named support packages. Grant Cobra/pflag only to wiring and commands, Charm only to rendering, koanf/TOML only to the config loader and the SDKs only to their adapters. Declare exact vendor roots and required nested paths. Never grant a whole layer access to all its peers.

## Packages and symbols

In issue 4 remove the superseded `stdlib-only-front` stubs from the repository `.go-arch-lint.yml` and `.golangci.yml`. Scope `golangci` `depguard` to `**/internal/domain/**/*.go`. Deny `flag`, `os/exec`, `net/http`, `os`, `net` and network subpackages, Cobra, `pflag`, `koanf`, Charm, OTel, command-line tool wiring, and adapters. Keep file/process reads outside the domain. Configure `forbidigo` with type analysis and domain-scoped exclusions so aliases also fail for `os.Exit`, `os.Args`, `os.Stdin`, `os.Stdout`, `os.Stderr`, `os.Getenv`, `os.LookupEnv` and `fmt.Print`, `Printf`, `Println`. Permit pure formatting such as `fmt.Sprintf`. Forbid direct filesystem calls in command leaves too. Keep fixtures outside production packages. Include a domain importing Cobra, a leaf importing a sibling, an adapter importing the Factory, an aliased print call, an unclassified package, and a permitted pure formatter. Require the expected diagnostic for each denial. See `factory/agent-capacity/.go-arch-lint.yml`, `factory/github-metrics/.golangci.yml` and `lib/rules/testing/defs.bzl` at `ec917d3c48cf`.

## Shared code and test edges

Keep Binary-specific policy and wiring in internal. Classify each experimental package, each stable package and each test helper as its own component. Use [the per-package allowlist](K-experimental-packages.md) in x and the support module. A graduation Chore supplies two consumers, docs and a passing mutation score, then removes the x copy. Deny support → x and all shared-package → command-line tool edges.

In config, root may use schema, paths, and secret. Those three packages have no edge to load or to each other. Only load may use `koanf`, `mapstructure`, TOML, and runtime IO. Add depguard/forbidigo checks for ambient reads and decoder imports outside load. Keep the parity checker test-only. For directories whose tests import a helper, allow its edge in go-arch-lint as described in [K](K-experimental-packages.md). Pair Bazel's `testonly` analysis with a source import check on non-test Go files. Include legal external-test and illegal production fixtures in arch CI. Apply the direct print and exit ban to command leaves as well as domain packages.
