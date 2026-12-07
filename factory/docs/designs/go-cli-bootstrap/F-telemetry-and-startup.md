---
type: Design Appendix
title: Telemetry and startup
description: Correlate one command log and trace while limiting startup time.
tags: [cli, telemetry, performance, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Telemetry and startup

[Design overview](README.md)

<!-- cspell:words benchmem benchstat cuelang inittrace logr tracestate -->

Source paths on this page refer to `tbhbdev` at `ec917d3c48cf`.

## Existing signal path

Python instruments agent launch and exec at the command boundary. At launch, the wrapper resolves the command path, records allowed attributes and preserves the result even if instrumentation fails. It looks for the `OTLP` endpoint and allowed destinations in the environment, then managed settings, then user settings. For trace correlation, the library accepts W3C parent context and records the exit code. See `factory/cli/src/tbhbdev/agent/command.py`, `factory/cli/src/tbhbdev/telemetry.py` and `lib/telemetry/src/tbhb_telemetry/instrumentation.py`.

Services send logs to Loki. Alloy accepts `OTLP` over HTTP or gRPC and routes logs to Loki and traces to Tempo. The event gateway already shows how to pass a Go logger and providers into program code and bridge slog to OTel. See `ops/o11y/config/alloy/config.alloy`, `factory/event-gateway/cmd/event-gateway/telemetry.go` and `factory/event-gateway/cmd/event-gateway/otlp.go`.

## Command boundary

1. At process entry save the start time. Bind IO and resolve the command class before parsing its inputs. Use the fixed command path as the span name and the value of `tbhb.cli.command`. Use just the binary name when an unknown command fails to parse.
2. Give the invocation its own providers, tracer and `slog.Logger`. Pass the active context through Cobra and log with `LogAttrs(ctx, ...)`. Extract `TRACEPARENT` and `TRACESTATE`. A valid parent gets a child span. Otherwise the command starts a trace. Use one child span for the GitHub read with method and status, omitting the URL.
3. Emit one completion log with level, command path, duration and `process.exit.code` while the span is active. Set resource `service.name=tbhbdev-next` and `service.version` from the build. The `OTLP` log record contains the trace and span IDs. Use the SDK log exporter or copy the allowlisted attributes with `record.WalkAttributes`. The gateway’s `otlpLogs.Export` omits this walk. Assert the fields on the received wire record. Finish the span with the exit code and a bounded error class. Never include `argv`, config values, credentials, file paths, repository arguments, or response bodies in either signal.
4. Send `OTLP`/HTTP logs and traces to the same allowed collector on the corresponding HTTP paths. Honor `OTEL_SDK_DISABLED=true`. Take `OTEL_EXPORTER_OTLP_ENDPOINT` first, with `TBHB_TELEMETRY_ENDPOINT` as its existing environment fallback. For hooks and work commands, fill each missing endpoint or allowlist from `/Library/Application Support/ClaudeCode/managed-settings.json` on macOS or `/etc/claude-code/managed-settings.json` on Linux, then `$CLAUDE_CONFIG_DIR/settings.json` (default `~/.claude/settings.json`). Open non-blocking, check the opened descriptor is a regular file and read at most 64 KiB plus one byte. Ignore oversize or invalid files. Honor `TBHB_TELEMETRY_ALLOW_HOSTS` and the Python loopback rule before dialing. With no configured endpoint, use no-op providers for this command-line tool.
5. End the span before flushing. Flush logs and traces concurrently under one **100 ms total** shutdown deadline with retries off. At executable startup suppress output from the SDK logger and error handler with `otel.SetLogger(logr.Discard())` and `otel.SetErrorHandler` on a discard handler. A failed or slow export may drop either signal. On export failure, keep the command's exit status and never repeat the work. Stop at the shutdown deadline. Give human errors to the root's stderr writer.

Help and version are local fast paths. With no explicit telemetry environment they skip file discovery and use no-op providers. With an allowed endpoint in the environment they can emit both signals under the same deadline. An actual hook always uses managed discovery unless telemetry is off.

Verify with an in-memory recorder and a local `OTLP` receiver fixture. Assert one completion log and one command span, matching IDs, exit code, inherited parent, and allowed attributes. Test off, denied, absent, and stalled collectors. Before release, issue one configured command and follow its log in Loki to the matching trace in Tempo.

## Per-PR budgets

The first native release build supplies the baseline, separately for each supported platform, and pinned toolchain. Commit measured values, margins, and build flags. Change them by a reviewed PR with before/after evidence, including on toolchain upgrades. Each deterministic gate is an affected, cached Bazel test.

| Measure | Test and initial margin |
| --- | --- |
| Startup imports | Inspect the transitive Go graph rooted at the fast-path packages for version and hook dispatch. Deny `cuelang.org/go`, `go-git`, `go-github`, OTel exporters, and terminal style libraries there. List the import chain on failure. Keep main composition separate from dispatch. Lazy construction alone can't remove initialization in each linked package. |
| Linked init | Execute the actual binary as a data dependency with `GODEBUG=inittrace=1` and `--version`. This checks the linked binary. Exclude CUE from its init allowlist. Schema commands invoke a separate CUE helper and budget its startup there. Check the allowlist and ceilings for init bytes and allocations (baseline + 10%). Ignore clock columns for gating. Pin environment and runtime settings and establish repeatable upper bounds on each native runner. |
| Hot allocations and IO | Use `testing.AllocsPerRun` on root construction, config load from fixtures, and hook dispatch with fakes. Record measured counts plus small fixed slack per path. Fail on any config, socket, exporter or terminal query while constructing the tree. |
| Release bytes | Read the reproducibly linked asset for each OS/arch. Gate at first measured size + 5% under the same strip and stamp settings. Cross-built assets only need a byte count. |

## Nightly timing

Run on quiet native Linux amd64 and macOS arm64 workers. Use pinned hyperfine with `--shell=none --warmup 5 --runs 100 --export-json`. Time the release binary's `--version` and `--help`. For the hook, 20 and T6 use the fixture from 12a, the test-only `tbhbdev-next-e2e` main with real dispatch and input. Issue 19 adds telemetry to that path. Time each with telemetry off and with a responding local collector. Replace it with an installed hook at the first port. Supply explicit environment for version and help, managed settings, and fixed stdin for the hook. Use piped streams, an isolated home, and a checked exit code. Record first run separately. Check receipt when enabled.

Report p50/p95, OS, CPU, Go version, flags, and build ID. Compare p95 with the median of the last ten comparable nightly p95s. Start history at the first measurement and alert at +20%. Collect Go benchmarks with `-run='^$' -bench=. -benchmem -count=20` per revision. For paired measurements, alternate twenty single runs of baseline and candidate on the same worker. Run `benchstat base.txt candidate.txt`. Flag changes preceding 10% with p < 0.05 and compare with trailing history. Archive the size change on each platform and peak resident memory (+25% over its trailing median). Measure request latency separately. Exercise a stalled collector with a watchdog and bounded flush. File an issue on a nightly regression. [Testing](L-testing.md)

Set absolute latency budgets from the first native build. Use pprof or trace to explain regressions. Defer `PGO` until a profile shows a CPU-bound command. Keep results in CI artifacts. [`benchstat`](https://pkg.go.dev/golang.org/x/perf/cmd/benchstat) · [Go performance monitoring](https://go.dev/wiki/PerformanceMonitoring)
