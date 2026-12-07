---
type: Design Appendix
title: Bootstrap epic delivery
description: Verify a real read, publish the four artifacts and switch the Go install safely.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Bootstrap epic delivery

[Design overview](README.md)

<!-- cspell:words benchstat testscript -->

Owners record post-merge evidence on the [Epic issues](H-bootstrap-epic.md).

## Repository reads

| Issue | `blocked_by` | Touches | Outcome | Verification |
| --- | --- | --- | --- | --- |
| 14. Expose Python reservation | [] | Python command registry and `gh_app/shim.py` | Add the capability probe and reserve-only branch. | Run Python lint, typing, and import checks. Race a reservation and shim call for the last slot. Exactly one succeeds. Cover marker-only sessions, malformed config, refusal, and ordinary forwarding. Use a fake `gh`. Keep mutation nightly. |
| 15. Bind credentials and quota | [14, X1, 7, L1] | `internal/adapters/{credential,quota}`, published x/process pin | Use X1 for real-gh lookup and the Python bridge. | Check the shim should skip on PATH, the session settings appear in real `gh` and an old launcher receives only the safe probe. Confirm helper timeout, failed reservation, and missing token can't send HTTP. |
| 16. Use the repository reader | [15, 11] | `internal/domain/repo`, `internal/adapters/github` | Add `repo.View` and its `go-github` adapter with the pinned `certifi` pool, fixed origin, and request policy. | With a local `TLS` server verify method, path, single reservation, auth, response projection, certificate refusal, redirects, 401/403/404, malformed JSON, and deadline. Run parser fuzz seeds, rapid and `gobco_test`. |
| 17. Wire `repo view` and prove the process (**file later**) | [16, 12a, U1] | `internal/cmd/repo/view`, `internal/e2e`, test-only binary | Add leaf, plain and JSON writer cases, and the test endpoint to 12a’s `tbhbdev-next-e2e` main. | Check parsed `runF` options. `testscript` runs the linked binary with fake `gh`, real quota helper, and fake GitHub. Assert exact streams, status, auth and request count on success and refusal. Test both help spellings and prove production ignores test endpoint/CA overrides. |

See `factory/cli/src/tbhbdev/{read/github.py,gh_app/shim.py,github_tls.py}`. [Adapter contract](N-adapters.md) · [Binary test seam](L-testing.md)

## Telemetry, release, and install

| Issue | `blocked_by` | Touches | Outcome | Verification |
| --- | --- | --- | --- | --- |
| 18. Resolve endpoint settings | [4] | Telemetry settings adapter and discovery fixtures | Read environment, managed and user settings, and enforce the allowlist. | Cases cover precedence, turn off switch, absent files, named pipe, non-regular file, oversized input, and disallowed destination with zero dials. |
| 19. Export the command log and span | [12a, 18] | command-line tool invocation, OTel adapters, and local receiver tests | Add the invocation logger and providers, attribute allowlist, silent SDK, and bounded concurrent flush. | Decode the received `OTLP` records. Check parent/trace IDs, command, duration, and status. A sentinel never appears. Compare streams and exit with exporters off, denied, healthy, and stalled. The owner traces the 12a hook fixture using managed settings from Loki to Tempo. |
| 20. Measure startup | [12a, T6] | Nightly workflow, benchmark sources, native baselines, and report artifacts | Add nightly hyperfine runs for release version and the 12a hook fixture, telemetry on and off, and `benchstat` at 20 samples. | Attach native p50/p95 and trailing medians, `benchstat` comparisons, size diffs and stalled-collector results. Replay an over-budget report and verify it raises a nightly alert. Owner records the first runs on both platforms. [Budgets](F-telemetry-and-startup.md) |
| 21. Build and verify four artifacts | [12] | Release build targets, workspace status, and asset verifier | Add cross-build, release stamp, `SHA-256` manifest and the platform checks in [G](G-release-and-install.md). | Build twice with identical stable inputs, linked version/commit and `-s`. Require matching `go tool buildid` and `SHA-256`. Verify format, CPU, digest and embedded stamp on all four, root `--version --json` on three declared runners and structural checks on Intel macOS. A missing or mismatched asset fails. |
| 21a. Stamp Go calls in runs | [12a, 21] | Go invocation boundary, stamp helper, and fixtures | Stamp the running build. | With run log and stamp directory, record linked version, commit, executable, and kind. Concurrent same-kind calls produce one Go marker per build, alongside the Python marker. Land before tagging v0.1.0. |
| 22. Write the command-line tool tag and publish (**file later**) | [12b, 13, 17, 20, 21a, U1b, 7] | command-line tool tag writer and release workflow | Use reviewed-main dispatch, creation of protected tags for the binary, draft upload, and immutable release publication. | Rehearse a draft and same-commit retry. Reject stale pins, mismatched commits, and incomplete drafts. After merge the repo administrator checks the tag restrictions for the binary. Release owner dispatches the first production release and records its peeled commit and manifest. |
| 23. Stage a verified install | [21] | Python install package and staging tests | Extend the existing Python installer with explicit version/asset selection, checksum and stamp verification in a temporary directory. Compare root `--version --json` to the expected stamp. | In a temporary home, fail cleanly for unsupported OS/CPU, bad download, wrong checksum, or commit. Verify a staged executable by its own version output. |
| 24. Switch, upgrade and roll back (**file later**) | [22, 23] | Python installer dispatch, install lock, link switch, and install docs | Wire `tbhbdev install next VERSION` to stage a verified binary. Take the Go install lock before replacing the link atomically. Document the opt-in install and rollback. | Test idempotence, interrupted and concurrent installs, upgrade, and rollback. Compare Python entry, version, and hook digests. After merge the install owner exercises two verified release builds on Linux and macOS. Verify rollback and read a setting and performs one authenticated `repo view` through the installed entry. Release owner supplies the second reviewed build when needed. |
| 25a. Select and transfer the Go asset | [23] | Python release pin, remote platform probe, and transport helper | Stage verified bytes for the run host behind an unselected launch path. | Test OS/CPU normalization, manifest pin, cache and transfer metadata with a fixture release. Fail a bad manifest or unsupported platform. |
| 25. Bundle the published Go release in Python agent launch (**file later**) | [24, 25a, B3, 5, T5, T7a, T7b, D3, D4, D5, D6, D7, D8, D9, D10, D11, T8, T4a, T1a, T1b, T1c] | Python launch wiring, bundle receive/start, PATH, and build record | Stage for the run host. | Refuse missing, altered or wrong-platform bytes before the harness. A real launched call resolves inside `NAME.cli/bin` and matches the manifest and Go stamp. [Launch contract](G-release-and-install.md) |

Use fixture releases for build, staging, and transfer.

**Done when.** Issue 22 publishes `factory/cli/v0.1.0` from the approved bootstrap commit, including the four bootstrap leaves and 21a, after all four assets pass issue 21. Issue 24 installs that release on every agent host and records upgrade and rollback evidence on both operating systems. Check installed config origins, masked secrets, a malformed file, and a real authenticated read. Issue 25 is the last release issue. S7 follows the shared docs schema when available. X2 and X3 land with their consuming ports. Record one successful Python-launched run per host, its in-run path, version, commit and matching `SHA-256`, plus the missing/tampered-asset refusal tests. Close after those records, the [cached checks](H-bootstrap-checks.md) and the first nightly results are on the Epic. [Port map](I-port-map.md) · [Separate Lean rule](P-lean-rule-issue.md)
