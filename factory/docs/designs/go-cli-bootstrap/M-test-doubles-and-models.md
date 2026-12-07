---
type: Design Appendix
title: Test doubles and loop models
description: Choose a real boundary where its semantics matter and replay the same events in the model and Go.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Test doubles and loop models

[Design overview](README.md)

<!-- cspell:words benbjohnson gliderlabs knownhosts processtest testscript -->

## Files, children, and SSH

| Boundary | Default fixture | When to go farther |
| --- | --- | --- |
| Files | Use real files under `t.TempDir()`. Supply `os.Root` when a command must stay inside that directory. Use `testing/fstest.MapFS` for read-only input. | Use go-billy's in-memory filesystem for a writable fake shared with go-git. Inject a narrow hand fake for a write failure or permission error. Exercise rename, confinement, permissions, and locks on the real filesystem. |
| Subprocess | One runner accepts context, executable, `argv`, environment, and streams. Match a recording fake to the domain interface. For binary tests register fake `git`, `gh` and `ssh` programs in the test executable and put their executable entries on the child's PATH. | Re-exec the test binary as a registered helper command to exercise the real exec adapter's exit, signal, timeout, and pipe behavior. A `testscript` command alone is invisible to a separate binary. |
| SSH | Start with system `ssh` through the runner. This keeps the operator's config aliases, ProxyJump, ControlMaster, agent socket and known-host checks. Assert the arguments and exit mapping with a fake program. | For a protocol test start `gliderlabs/ssh` on a loopback ephemeral port, record the command and supply a test host key and `known_hosts` file. Use testcontainers-go with OpenSSH for a Docker-backed integration check of actual `sshd` features. If a port needs a native client, use `x/crypto/ssh`, `knownhosts`, `agent` and `pkg/sftp` with explicit config translation and parity tests. |

The listed test dependencies are proposals. Preserve the existing boundaries are `factory/cli/src/tbhbdev/support/process.py`, `agent/transport.py` in that tree and the lock in `gh_app/shim.py` at `ec917d3c48cf`. `gh` `a2e5290` supplies a subprocess stub registry in `internal/run`. Use synthetic credentials and configuration. For negative checks, `lib/rules/testing/defs.bzl` exports `expect_failure_test`. Its `tests/script_test.bzl` is an internal test fixture with no data attribute. Use a cached Go test with explicit binary data for the install and pin checks.

## Choosing a fake

These are house rules [J] for `docs/standards/go-testing.md` (S2). [V] denotes a source checked in the research, [S] a search snippet and [U] an unverified claim.

1. Start with a cheap real dependency. Use a temp directory for file effects and a real HTTP client against `httptest.NewServer` or `NewTLSServer` for requests. Use `fstest.MapFS`/`TestFS`, `iotest` and `slogtest.TestHandler` where their behavior fits. Introduce a double for a slow, unsafe or nondeterministic dependency, or to provoke a specific failure. [V] [HTTP fixtures](https://pkg.go.dev/net/http/httptest) · [Filesystem fixtures](https://pkg.go.dev/testing/fstest)
2. Return concrete implementations. Define the interface at the consumer when a second adapter or the first fake needs it. Allow at most five methods (D6). Write a state-based fake in the consumer's `_test.go`. Assert on results and visible effects. Share it in a sibling test package such as `process/processtest` only when another consumer needs it. Give shared helpers a `testonly` Bazel target (T4). Compare structures with `cmp.Diff(want, got)` and label the diff `(-want +got)`. Reserve golden files for large structured results or byte-level protocols. Update only with an explicit local `-update`. [V] [Go interface guidance](https://go.dev/wiki/CodeReviewComments#interfaces) · [Package placement](K-experimental-packages.md)
3. For deadlines, retries and goroutine coordination, start with `testing/synctest.Test`. Create cooperating channels inside the bubble and use `synctest.Wait()` to observe quiescence. Its virtual clock advances when all goroutines in the bubble durably block. Real sockets and external processes need a separate adapter test. If time and external IO must interact outside the bubble, document why and inject a small clock backed by clockwork. Issue T8 checks test files for `time.Sleep` outside a `synctest` bubble or a reasoned exception. Avoid wall-clock sleeps and benbjohnson/clock. [V] [Testing time in Go](https://go.dev/blog/testing-time)
4. Allow a generated fake only for a wide third-party interface whose hand fake would obscure the tested contract. For owned code, narrow the consumer's interface. Prefer `moq` or counterfeiter stubs and assert on state. A strict call count or sequence needs a contractual reason, such as exactly one quota reservation. Pin the generator, commit the fake for ordinary Go tools and regenerate/diff in a cached Bazel test. D6 checks generator provenance and rejects generated fakes for owned interfaces. The `rules_go` mock macro information in the research came from snippets [S]. Its availability is outside this design's assumptions. [V] [`moq`](https://github.com/matryer/moq) · [counterfeiter](https://github.com/maxbrunsfeld/counterfeiter)

## Loop ports

Write the rule as `Step(state, event) → (state, effects)`. A typed event records what happened, including the result of an external effect. The runner executes effects through adapters and feeds their results back. Put scheduling and persistence outside `Step`. Temporal can use the same rules when it takes over orchestration. See the current head/pass decision in `factory/cli/src/tbhbdev/pr_loop_behind.py` and `docs/models/pr-loop/specs/tla/Orchestrator.tla` at `ec917d3c48cf`.

1. Give each port a shared event vocabulary, state projection, and initial state. Capture sanitized ordered events with expected state and effects after each step. Include one real incident trace and a reachable success path. Run rapid state-machine tests against the production `Step`.
2. A cached Go replay test folds those events through `Step` and compares every projected state and effect. Feed the same fixture to a TLA+ replay harness that constrains the model to each observed transition. Check safety at each step and check liveness separately with stated fairness. For Alloy, encode the bounded trace as ordered states and transition relations. Require a satisfying witness for a valid trace and an unsatisfiable result for an intentionally illegal step. Check that the trace is reachable before relying on its invariant result.
3. Reuse `tla_model_check_test` and `alloy_check_test`, and `gft_lint_test` for applicable model metadata. Port Python's `factory loop conform` as `loop check` in Go and set the existing `loop_conform_test` command attribute to the Go binary for each migrated loop. Verify a valid kit and an intentionally broken trace. Main already has model fixtures and kit checks. The Go event-to-model replay adapter is new work for each loop port. See `docs/models/pr-loop/testdata/IncidentReplay.tla`, `docs/models/pr-loop/BUILD.bazel`, `factory/cli/loop_conform.bzl` and `lib/rules/formal/{tla,alloy,gft}/defs.bzl` at `ec917d3c48cf`.

For the bootstrap, verify the quota race and install rollback through the process tests. Defer Lean proofs until the Bazel rule exists. [Separate Lean rule issue](P-lean-rule-issue.md)
