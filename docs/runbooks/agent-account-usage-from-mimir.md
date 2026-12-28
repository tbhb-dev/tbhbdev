# Read agent account usage from Mimir

Use this runbook to see how much of each plan window an agent account has used. It reads the `agent_capacity_*` metrics that the `agent-capacity` exporter writes to Mimir. You can read them in Grafana Explore, or through the Grafana HTTP API.

## Metrics

Each plan window of each account produces one series per metric. OpenTelemetry names become Prometheus names with dots replaced by `_` and a unit suffix added.

| Metric | Unit | Meaning |
| --- | --- | --- |
| `agent_capacity_window_utilization_ratio` | ratio, 0 to 1 | Share of the plan window already used. |
| `agent_capacity_window_reset_time_seconds` | Unix seconds | When the window resets, if the source reports a reset time. |
| `agent_capacity_snapshot_age_seconds` | seconds | Age of the observation behind the reading. |

The exporter also writes `agent_capacity_window_tokens` with the extra labels `model` and `token_type`. It counts tokens from Claude transcripts and this runbook leaves it out.

### Labels

| Label | Values |
| --- | --- |
| `agent_plan_vendor` | `anthropic`, `openai`, `google` |
| `agent_plan_window` | `5h`, `7d`, `7d_opus`, `7d_sonnet`, `other` |
| `agent_account` | The account alias, not an email address. |
| `agent_capacity_source` | `claude_statusline`, `claude_transcript`, `codex_rollout`, `codex_probe`, `agy_statusline` |
| `agent_capacity_freshness` | `fresh`, `carried` |
| `agent_plan_bucket` | `gemini` or `3p`, set for Antigravity readings. Other vendors have no such label. |

The same account and window can appear from more than one source, and from more than one host as `host_name`. Combine them with `max by (...)` when you want one value per window.

### Antigravity buckets

Antigravity (vendor `google`, source `agy_statusline`) reports a quota per model group. The `agent_plan_bucket` label holds the group:

- `gemini` is the Gemini model group.
- `3p` is the group of third-party models.

Antigravity windows are `5h` and `7d` (its `weekly` window). Each bucket has its own series, so a query that ignores `agent_plan_bucket` mixes the two groups. Keep the label in `by (...)` to see them apart, or take the `max` across them to see the tightest quota.

## Exporter and freshness

`agent-capacity serve` reads its sources every 60 seconds by default and exports through OpenTelemetry. It reads passive local sources. These are the Claude status line and transcripts, the Codex rollout files, and the snapshots that `agent-capacity probe` stores for Codex and Antigravity.

A reading is `fresh` for 10 minutes after its observation for Claude, and for 30 minutes for Codex and Antigravity. After that the reading is `carried`: the exporter keeps exporting the last value, and `agent_capacity_snapshot_age_seconds` keeps growing. The reading stays `carried` for 6 hours, and beyond that until its reset time. After that the exporter drops it and stops writing its series. The alert `AgentPlanCaptureStale` keeps firing for an account without a fresh reading for up to seven days. A dropped series doesn't end it.

An idle account keeps its last value. A growing `agent_capacity_snapshot_age_seconds` means the source is idle or stopped, not that the usage changed. Check the age before you trust a number.

## Explore

1. Open Explore and pick the `Mimir` data source.
2. Switch the editor to Code mode and paste a query from the Queries section.
3. Run it as an instant query for the current value, or as a range query for a graph.

## Grafana HTTP API

Grafana proxies the Prometheus API of the data source with the unique identifier `mimir`. Use a service account token with the Viewer role. Set `GRAFANA_URL` to your Grafana address and `GRAFANA_TOKEN` to the token.

```sh
curl -sG "$GRAFANA_URL/api/datasources/proxy/uid/mimir/api/v1/query" \
  -H "Authorization: Bearer $GRAFANA_TOKEN" \
  --data-urlencode 'query=max by (agent_plan_vendor, agent_account, agent_plan_window) (agent_capacity_window_utilization_ratio)'
```

A good response has `"status":"success"` and the series under `data.result`. For a range, call `/api/v1/query_range` on the same path with `start`, `end` and `step`.

## Queries

Current usage per account and window:

```promql
max by (agent_plan_vendor, agent_account, agent_plan_window) (
  last_over_time(agent_capacity_window_utilization_ratio[6h])
)
```

Current usage as a percentage, busiest accounts first:

```promql
sort_desc(
  100 * max by (agent_plan_vendor, agent_account, agent_plan_window) (
    last_over_time(agent_capacity_window_utilization_ratio[6h])
  )
)
```

Accounts over 80 percent of any window:

```promql
max by (agent_plan_vendor, agent_account, agent_plan_window) (
  last_over_time(agent_capacity_window_utilization_ratio[6h])
) > 0.8
```

Fresh readings alone, so idle accounts drop out:

```promql
max by (agent_plan_vendor, agent_account, agent_plan_window) (
  last_over_time(agent_capacity_window_utilization_ratio{agent_capacity_freshness="fresh"}[5m])
)
```

Antigravity usage for each bucket:

```promql
max by (agent_account, agent_plan_window, agent_plan_bucket) (
  last_over_time(agent_capacity_window_utilization_ratio{agent_plan_vendor="google", agent_plan_bucket=~"gemini|3p"}[6h])
)
```

Seconds until each window resets:

```promql
max by (agent_plan_vendor, agent_account, agent_plan_window) (
  last_over_time(agent_capacity_window_reset_time_seconds[6h])
) - time()
```

Age of the freshest observation for each account, to spot a stopped source:

```promql
min by (agent_plan_vendor, agent_account) (agent_capacity_snapshot_age_seconds)
```

Series by freshness, to see how much of the data is stale:

```promql
count by (agent_plan_vendor, agent_capacity_freshness) (agent_capacity_window_utilization_ratio)
```

## Limits

- A window's series disappear when the exporter drops its reading, so an empty result can mean a stopped source rather than zero usage.
- The reset time moves forward when a window resets. The ratio drops back toward zero at that point.
- Don't put account emails, hostnames or Grafana addresses in tickets or commits. Use the account alias.
