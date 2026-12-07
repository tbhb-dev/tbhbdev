---
type: Design Appendix
title: Environment reference
description: Map settings and loader controls to registered keys and account for named Python inputs.
tags: [cli, go, config, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Environment reference

[Design overview](README.md)

<!-- cspell:words tracestate -->

S6 covers named inputs from `factory/cli/src/tbhbdev` at `ec917d3c48cf` on main. Each row gives the proposed Go binding and fallback. Secret references specify credential locations. Raw tokens are sensitive even when their reference flag is **No**. [Cascade](D-config-sources.md) · [Run and harness bindings](D-run-environment.md)

## Settings and loader controls

Config discovery ignores Git directory overrides, set, or empty. Layer permissions follow the selected filesystem paths.

| Variable | Go key or disposition | Type | Default when absent | Owning command | Secret ref |
| --- | --- | --- | --- | --- | --- |
| `AI_AGENT` | `output.ai_agent` | nonempty marker | off | result leaves | No |
| `CLAUDECODE` | `output.claudecode` | nonempty marker | off | result leaves, `gh` shim | No |
| `GH_CONFIG_DIR` | `runtime.gh_config_dir` | credential directory | `gh` discovery or run-local directory | agent, `gh` guard | Yes |
| `GH_ENTERPRISE_TOKEN` | Dropped (filtered) | sensitive token | unset | repo bootstrap | No (raw) |
| `GH_HOST` | Dropped (filtered) | host | unset | repo bootstrap | No |
| `GH_REPO` | `github.repo` | repository selector | discover from Git | pr | No |
| `GH_TOKEN` | `runtime.github_token` | sensitive token | issues App credential when no job token | issue write | No (raw) |
| `GITHUB_ACTIONS` | `runtime.github_actions` | literal true marker | off | issue write | No |
| `GITHUB_ENTERPRISE_TOKEN` | Dropped (filtered) | sensitive token | unset | repo bootstrap | No (raw) |
| `GITHUB_TOKEN` | Dropped (filtered) | sensitive token | unset | repo bootstrap, issue write | No (raw) |
| `GIT_COMMON_DIR` | Ignored by config discovery | path | walk from `cwd` | all config users | No |
| `GIT_DIR` | Ignored by config discovery | path | walk from `cwd` | all config users | No |
| `GIT_WORK_TREE` | Ignored by config discovery | path | walk from `cwd` | all config users | No |
| `HOME` | `paths.home` | directory | OS account home | all path users | No |
| `NO_COLOR` | `output.no_color` | nonempty marker | off | result leaves | No |
| `OP_CONNECT_HOST` | `runtime.op_connect_host` | URL | unset | op guard | No |
| `OP_CONNECT_TOKEN` | `runtime.op_connect_token` | sensitive token presence | absent | op guard | No (raw) |
| `OP_SERVICE_ACCOUNT_TOKEN` | `runtime.op_service_account_token` | sensitive token presence | absent | op guard | No (raw) |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `telemetry.endpoint` | URL | run fallback, then managed/user discovery | agent, instrumented commands | No |
| `OTEL_RESOURCE_ATTRIBUTES` | `runtime.resource_attributes` | comma-separated key=value pairs | empty map | agent, Bazel wrapper | No |
| `OTEL_SDK_DISABLED` | `telemetry.disabled` | boolean | false | instrumented commands | No |
| `PGDATABASE` | `analytics.database` | text | analytics | analytics | No |
| `PGHOST` | `analytics.host` | host | localhost | analytics | No |
| `PGPORT` | `analytics.port` | integer | 5432 | analytics | No |
| `PGUSER` | `analytics.user` | text | `analytics_owner` | analytics | No |
| `TBHBDEV_AUDIT_LOG` | `issue.audit_log` | path | ~/.local/state/tbhb/content-audit.jsonl | issue | No |
| `TBHBDEV_CONFIG` | `load.file` | path | discover five files | all config users | No |
| `TBHBDEV_GITHUB_TIMEOUT` | `cli.github_timeout` | duration | `20s` | repo view | No |
| `TBHBDEV_ISSUE_JOURNAL` | `issue.journal` | directory | cache root/tbhb/issue-journal | issue | No |
| `TBHBDEV_ISSUE_STORE` | `issue.store` | path | .tbhbdev/issues.json for snapshots, .tbhbdev/issues for vault writes | issue | No |
| `TBHBDEV_ISSUE_WRITER` | `issue.writer` | vault or GitHub | GitHub for qualified comments, otherwise command routing | issue | No |
| `TBHBDEV_LOKI_URL` | `loop.loki_url` | URL | required to query | self-improve | No |
| `TBHBDEV_NO_USER_CONFIG` | `load.no_user_config` | boolean | false | all config users | No |
| `TBHBDEV_OUTPUT` | `output.format` | enum human/plain/json | agent or terminal detection | result leaves | No |
| `TBHBDEV_TEST_TOKEN` | Dropped (test override) | sensitive token | platform credential store | Connect consumers | No (raw) |
| `TBHB_MIMIR_URL` | `agent.mimir_url` | URL | required for usage query | agent launch | No |
| `TBHB_RUN_ID` | `runtime.run_id` | run ID | absent (refusal log uses `_none`) | agent, refusal hooks | No |
| `TBHB_TELEMETRY_ALLOW_HOSTS` | `telemetry.allow_hosts` | host list | managed/user discovery, then loopback rule | agent, instrumented commands | No |
| `TBHB_TELEMETRY_ENDPOINT` | `telemetry.fallback_endpoint` | URL | no run override | agent, instrumented commands | No |
| `TERM` | `output.term` | terminal type | no dumb-terminal override | result leaves | No |
| `TRACEPARENT` | `runtime.traceparent` | W3C trace parent | start a trace | agent, instrumented commands | No |
| `TRACESTATE` | `runtime.tracestate` | W3C trace state | absent | instrumented commands | No |
| `XDG_CACHE_HOME` | `paths.cache_home` | absolute directory | ~/.cache | issue | No |
| `XDG_CONFIG_DIRS` | `paths.system_config_dirs` | colon-separated paths | /etc/xdg | all config users | No |
| `XDG_CONFIG_HOME` | `paths.config_home` | absolute directory | ~/.config | all config users | No |
| `XDG_DATA_HOME` | `paths.data_home` | absolute directory | ~/.local/share | install, `gh` | No |
| `XDG_STATE_HOME` | `paths.state_home` | absolute directory | ~/.local/state | agent, `gh`, identity | No |

The loader switch also binds `--no-user-config[=true|false]`. The operator observed `AI_AGENT` and `CLAUDECODE`. Use the latter for both quota and output. Python sets `NO_COLOR` for a child and sends `TRACEPARENT` to children. Their Go input bindings, and `TERM` and `TRACESTATE`, are part of the new output and telemetry contracts. Keep token bytes in the credential adapter. For the op guard, carry only presence. [Output selection](C-output-and-errors.md) · [Telemetry](F-telemetry-and-startup.md)

## Generate and check the reference

U2 reads the embedded CUE registry and emits one row per name, sorted within each section. Store the environment name, key or drop reason, input kind, type, absent behavior, owner, allowed layers, sensitivity and secret-reference bit. Keep dropped names as migration data. Mark planned port bindings until a caller needs them. Render deterministically and compare bytes with the committed standard in a cached Bazel test. Fail on duplicate names, missing columns, missing owners or a file binding for raw credentials.

Trace Python inputs through direct lookups, subscripts, imported constants, concatenations, membership tests, loops, supplied mappings, and child allowlists. `analytics/settings.py` iterates four names, `guard/op/decision.py` builds the service-token name and `agent/driver/version_heal.py` copies an allowlist. `agent/worktree_errors.py` scans arbitrary values for redaction. That operation has no named binding. Drop the bulk scan in Go and redact at the adapter.

Check the Python inputs in these tables against bound or explicitly dropped rows. For Go, generate named accessors and key IDs. A typed analyzer rejects direct or aliased process-env reads outside the declared boundary, unregistered names and runtime lookups without a closed registry. Test an unknown constant and an alias. Check that every active binding has a consumer, and every consumer has a row. Check process-only inputs against the adapter in the table. A new variable or a changed default must change the generated reference. [First lint rules](E-modules-and-bazel.md) · [Bootstrap checks](H-bootstrap-tooling.md)
