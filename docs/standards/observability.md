---
type: Standard
id: observability
practice: software-development
title: Observability standard
description: Language-neutral rules for logs in Loki, export through the loopback collector, and shared attribute names with bounded metric labels.
status: active
owner: tools
updated: "2026-12-08"
---

# Observability standard

## Purpose

Use this standard to make every service's logs, traces, and metrics reach the same backends under the same names.
It states where logs go, how a process exports telemetry, and which attribute names and metric labels a service may use.

## Scope

This standard applies to every service, command, and agent run in this repository, in any language.
Rule IDs use the prefix `observability`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `observability-001` | `must` | Send the logs of every service to Loki, and keep standard output as a second copy. | One query finds any service's logs, and a collector outage loses nothing that standard output still holds. | Pull request review |
| `observability-002` | `must` | Export logs as OpenTelemetry Protocol (OTLP) log records, and put the run, request, or delivery identifier in structured metadata rather than in a label. | Loki keeps a small set of streams while a query still finds one run. | Pull request review |
| `observability-003` | `must` | Export traces, metrics, and logs over OTLP to the collector on the loopback address, port 4318 for HTTP or port 4317 for gRPC, and let the collector fan out by signal. | A service needs no backend address, and one place controls routing and limits. | Pull request review |
| `observability-004` | `must` | Read the export endpoint from `OTEL_EXPORTER_OTLP_ENDPOINT` and default it to the loopback address. | A host or test run can redirect export without a code change. | `//lib/telemetry/tests/unit:test_instrumentation` and pull request review for other languages |
| `observability-005` | `must` | Don't let an export failure fail, block, or slow the work it describes. | Telemetry is a side channel for the work, not a dependency of it. | Pull request review |
| `observability-006` | `must` | Set `service.name` on every resource and `deployment.environment.name` on every log resource. | Loki indexes the environment as a label, and every signal names its source. | Pull request review |
| `observability-007` | `must` | Take attribute names from the OpenTelemetry semantic conventions first, and otherwise use a lowercase dotted name under the `tbhb.` prefix. | Two services that record the same fact use the same name. | Pull request review |
| `observability-008` | `must` | Draw each metric label value from a closed set that the code states, such as a state, an outcome, or a kind. | The number of series stays fixed, so the metrics store can't run out of room. | Pull request review |
| `observability-009` | `must` | Keep identifiers, such as a session, run, request, user, or branch, out of metric labels, and put them in logs or traces. | An unbounded label creates a new series for each value. | Pull request review and the collector's `delete_key` statements, which drop session identifiers from metric datapoints |
| `observability-010` | `must` | Keep secrets, credentials, request bodies, and signature headers out of every log record, span attribute, and metric label. | Telemetry leaves the process, and so it can't carry what the process must keep. | Pull request review |

**Retired IDs (never reused):** none.

## How it's checked

Reviewers check each change that adds or edits logging, export, or metrics against this page.
The reviewer names the rule for each finding and asks for the attribute name, the label's value set, and the export endpoint in the change.

Run the shared documentation checks on this page after each edit. Vale checks its prose.

## Exceptions

- `observability-001`, `observability-002`, and `observability-003`: the GitHub metrics service doesn't yet export logs. It writes JSON to standard output, and its design adds the OTLP log handler. Its architecture decision 9 records the design.
- `observability-003`: Codex exports traces and metrics straight to the tailnet OTLP service on port 4318. Alloy has no listener on loopback port 4318 on an agent host, so Codex doesn't pass through it. The host telemetry role's README records this path.
- `observability-006`: older SDKs send `deployment.environment` and not `deployment.environment.name`. The collector copies the old name to the new one, so such a service may keep the old name until it upgrades.

## Related

- [Standard for writing standards](standards.md)
- [Configuration standard](configuration.md)
- [Go standard](go.md)
- [Repository instructions](../../AGENTS.md)
