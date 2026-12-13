---
type: Design Appendix
title: Testing the Go command-line tool
description: Connect properties written before code to fast checks, nightly exploration and binary tests.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Testing the Go command-line tool

[Design overview](README.md)

<!-- cspell:words benchstat fuzztime pgregory pkgtest rogpeppe testkit testscript -->

## Write the property before the code

In each domain design, record the property in plain words, its kind, whether it expresses safety or liveness, its assumptions and the test or model that can falsify it. Reviewers should be able to tell a wrong answer without reproducing the code. Use different kinds when they catch different mistakes. The scope decision follows [property-based thinking from Teleport](https://goteleport.com/blog/property-based-thinking/).

| Kind | Example property and limit | Check |
| --- | --- | --- |
| Invariant | Safety. At most one caller takes the last quota slot within one budget window under the shared lock. | Generate states with rapid. Race two processes against a real lock. |
| Expected result | Safety. If a reservation fails, the fake GitHub request count remains zero. | Count requests across the built-binary boundary. Also show it receives an allowed request. |
| Metamorphic | Safety. Changing an unrelated TOML table leaves the effective timeout unchanged, given a valid declared setting in each document. | Generate overlays and reorder independent keys with `pgregory.net/rapid`. |
| Inductive | Safety. Starting from a valid loop state, each accepted event preserves its invariant. | Generate event sequences. Check the precondition, next state, and reachable effects at each step. |
| Model-based | Liveness. Once faults stop and eligible work has a fair scheduler, a waiting loop eventually advances. | Model progress with TLA+ and replay finite steps in Go. A wall-clock timeout under injected failures can't establish eventual progress. |

Pair safety assertions with a witness that enters the relevant state. State fairness and fault assumptions for progress. Keep the oracle smaller than production. Give an agent one typed request, a table of cases and a reproducible failure to work from. Make golden updates explicit with an update flag and review the diff. The P follow-up found that an older cache's shutdown could leave a shared health metric wrong while another cache showed the correct value. Its authors used the same actions in a rapid state-machine test. Apply that correspondence to loop events. [the Teleport article on P follow-up](https://goteleport.com/blog/formal-methods-property-based-testing-p-language/) · [Trace replay](M-test-doubles-and-models.md)

## What runs when

| When | Check and evidence at `ec917d3c48cf` |
| --- | --- |
| Every affected PR | Cached race-enabled `go_test`, rapid properties, checked-in native fuzz seeds, import rules and `gobco_test` for branch and condition outcomes in production packages with tests that run without executable `runfiles`. The `gobco` scratch action doesn’t receive those files. Run packages that need them, including `internal/e2e`, as Bazel `go_test` targets with explicit binary data. Check parsed repository names, precedence and absent/zero/invalid config, redaction and every exit-table entry. See `factory/go.bzl`, `factory/agent-capacity/BUILD.bazel` and `lib/rules/go/defs.bzl`. |
| Nightly mutation | Declare `gomutants_test(tags = ["manual"])` and list the command-line tool, config and x targets explicitly in a schedule-only job in `.github/workflows/mutation-nightly.yml`. Use its `agent-capacity-mutation` job as the wiring example. Inspect surviving mutations by package. Reuse the gate and change slicing already wired in `lib/rules/go/private/gomutants.bzl` and `lib/rules/quality/defs.bzl`. Never run mutation as a PR gate. |
| Nightly fuzzing | Give every external parser/decoder a native `Fuzz…` target and a valid and malformed seed under `testdata/fuzz/Fuzz…`. Include TOML, GitHub payloads, issue front matter, hook stdin, and command-line tool tails as they land. Add a scheduled job that discovers targets per package and invokes `go test -run='^$' -fuzz='^FuzzName$' -fuzztime=30s` separately for each. Archive and reduce failures, file an issue and commit each reproducer as a seed. `factory/metrics/internal/adapters/ghclient/fuzz_internal_test.go` and `internal/adapters/receiver/fuzz_internal_test.go` in that module show native targets. The Go rule set has no timed fuzz rule. |
| Per-PR performance | Cached tests reject a forbidden startup dependency, an unlisted init package or excess init bytes/allocations, excess `AllocsPerRun` on tree/config/hook paths, a provider called during construction, or an oversized release binary. Carry the measured per-platform budget file as data. |
| Nightly stress | Select changed race-enabled Go tests since the last successful nightly. Run Bazel with `--runs_per_test=20 --nocache_test_results`. Keep the failing target, repetition, log, and revision for replay. |
| Nightly performance | Run native hyperfine p95 for version and hook with telemetry on and off. Compare with a trailing median. Run `benchstat` with 20 samples, archive size diffs, and investigate timing alerts. [Measures and margins](F-telemetry-and-startup.md) |

## Test the linked process

Use `github.com/rogpeppe/go-internal/testscript` and rapid as ordinary Go module dependencies. Declare `//factory/cli/cmd/tbhbdev-next:tbhbdev-next` in the linked-process Bazel `go_test` target’s `data`. Resolve it from `runfiles` and start it as a child with an isolated home, environment, and PATH. Assert exact stdout, stderr and exit for help golden files, JSON, pipes versus forced plain, malformed config, and unknown keys. Use adjacent `pkgtest` fakes, support/testkit for common setup and internal/e2e for the linked process. Enforce Bazel `testonly` and `depguard` on non-test files. See `lib/rules/go/e2e/smoke/BUILD.bazel` and `gh` `a2e5290`, `pkg/cmd/repo/view/view_test.go`.

Issue 12a creates `tbhbdev-next-e2e` with a second main in a separate package. Declare the fixture binary as `data` on the same test. Issue 17 reuses that main for `repo view` and also declares the real Python helper and fake `gh` executable as test data. Both mains call a shared run function taking the endpoint provider, `githubEndpoint`. The production file returns constants. Only the test variant reads the test origin and CA file. Give this target Bazel test-only visibility and exclude it from the release graph. A parent `httptest.NewTLSServer` provides a synthetic repository, records auth/method/path and counts requests. Supply fake `gh` credentials through a helper executable and invoke the actual Python quota helper with a temporary state directory and fake quota samples. Test success, refusal, missing token, 401, 403, 404, malformed payload, and deadline. With a positive user limit and `gh_budget.hourly_limit` set to zero in the worktree, assert refusal from the real helper and zero repository requests. Check ordinary binary help/version too, and prove its endpoint and trust can't override it by the test settings. Reserve live GitHub for post-merge acceptance of the later release. [Adapter](N-adapters.md) · [Process fixtures](M-test-doubles-and-models.md)
