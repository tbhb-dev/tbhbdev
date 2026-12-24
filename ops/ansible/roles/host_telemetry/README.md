---
type: Readme
title: The host telemetry role
description: Where run telemetry goes from a Linux agent host, and how to check that a run arrived.
tags: [ansible, telemetry, ops]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    surface: cli
    at: "2026-11-28T18:30:00Z"
---

`host_telemetry` installs Grafana Alloy on a Linux agent host and sends its logs and host metrics to the tailnet's OpenTelemetry Protocol (OTLP) service. This page records the endpoint that run telemetry uses. It records nothing about other accounts' live settings, which are unverified.

## Scope

The role targets Ubuntu agent hosts (`meta/main.yml`).

## Endpoint

The role derives its default endpoint, `http://otlp.<MagicDNS suffix>:4318`, from `tailscale status --json` on the host (`defaults/main.yml`, `tasks/main.yml`). The account config's `[agent.otel] endpoint` should match it. Codex appends `/v1/traces` and `/v1/metrics` to that URL in its private config.

## Paths

- Codex exports traces and metrics straight to that tailnet service over HTTP on port 4318.
- Alloy has no listener on loopback 4317 or 4318, so Codex doesn't pass through it.
- Alloy sends logs to the same service over HTTP on 4318. A separate unit, `alloy-otel-metrics`, sends host metrics.
- The launcher falls back to loopback port 4318 for its own telemetry when `OTEL_EXPORTER_OTLP_ENDPOINT` and `TBHB_TELEMETRY_ENDPOINT` are both unset. Those variables are independent of `[agent.otel]`.

## Listed log files

`host_telemetry_log_files` lists extra log files. Each entry has a `path` and a `service_name`, and becomes one Loki stream labeled by host. By default the list is empty. A [play for the operator Macs](../../playbooks/operator-macs-telemetry.yml) applies the role to `operator_macs`, and the inventory sets the paths.

An entry with `format: otel-json` reads each line as a JSON record with the keys `time` (a timestamp), `severity`, `service_name`, `namespace`, and `body`. The record's time becomes the entry time, its body the line, and the other three become the severity, service name, and namespace of the OpenTelemetry record.

## A configuration that another play writes

`host_telemetry_config_owner` names another play that writes `/etc/alloy/config.alloy`. On a host where the inventory sets it, the role skips that file and prints which play owns it. The role still installs and starts Alloy there, and still sets up host metrics. Changes to the role's own `config.alloy.j2` don't reach that host. By default the variable is empty, and the role writes the file.

## Check a run

After a run, search Tempo for its trace:

```text
{ resource.service.name = "codex_exec" && resource.tbhb.run.id = "RUN_NAME" }
```

Replace `RUN_NAME` with the run's name.

## Check a run's log

Alloy sends every line of each run log under `/home/agent/.local/state/tbhbdev/agent-runs` as service `tbhbdev-run-log`. Alloy attaches the run name as structured metadata (`run`) and doesn't add a label:

```text
{service_name="tbhbdev-run-log"} |= "remote cache" | run = "RUN_NAME"
```

## Run log permissions

Linux agent hosts enable `host_telemetry_run_log_acl`, which defaults to false.
This setting gives Alloy traverse access from `/home/agent` through the parent
of `/home/agent/.local/state/tbhbdev/agent-runs`. Read access on the run log
directory lets Alloy discover files. When the parent chain exists and the run
log directory is missing, the role creates it with mode `0700` and assigns
ownership to `agent` and its primary group.

On Linux, account setup restores Alloy's access after setting directory
modes. The role gives Alloy read access to existing `*.log` files.
New files inherit an Alloy read entry with a closed permission mask. The
launcher sets the log file to mode `0640` to enable that entry. Other run
files keep the mask closed.
