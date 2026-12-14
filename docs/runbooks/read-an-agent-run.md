# Read one agent run in Grafana

Use Grafana with Viewer access. Open **Dashboards**, then **Agents**, then **Run inside**. Start with the last seven days and use **Run** to select one completed run. Prefer a run with Bazel activity and a known outcome. Keep the same run selected throughout the review.

Set an absolute time range that includes the run from setup through its end record. Include full days around the run when checking the daily fleet panels. Record the selected run name and the range in UTC so another maintainer can reproduce the review.

To find the run's start and end timestamps, open Grafana Explore and select Loki. Replace `RUN_NAME` with the selected run name in this query.

```logql
{service_name="tbhbdev-run-host"} | json | run="RUN_NAME" | line_format "{{.tbhb_record}}"
```

## Review the panels

Use **Inspect** > **Data** on a panel when the chart or table looks wrong. In Grafana Explore, compare with the underlying Loki events or Tempo spans for the same run and range. For a fleet panel, compare against all runs and invocations in the relevant time window.

| Panel | What to check |
| --- | --- |
| How the run ended | Match the exit code and end reason to the end record. Check any published branch and PR. A clean exit can have an empty reason. |
| Phase seconds | Compare setup, model, and publication seconds with the run's end record. |
| Seconds to first push | Check that the phase means describe time up to first push for runs that pushed a branch. |
| Pushes and PRs | Count ended runs that pushed a branch and ended runs that opened a PR. |
| Lost runs by reason | Compare reason counts with lost runs in the range. Expect no data when there are no lost-run end records. |
| Exit codes | Compare the count for each exit code with the end records in the range. |
| Bazel invocations | Check that the selected run's invocation summaries appear with their targets, class, timing, actions, and cache hits. |
| Bazel cache hits and misses | Add the hit and miss counts from the selected run's invocation summaries and compare the totals. |
| Bazel wide commands per day | Compare the daily count with fleet invocations of class `wide`. |
| Bazel cache hit share | For days with cache lookups, compare the daily share with hits divided by hits plus misses. |
| Tool calls | For a Claude run, compare the recorded shell calls and their exit codes and output sizes. |
| Claude turn tokens | For a Claude run, compare input, output, and cache-read tokens with its API request events. |
| Claude turn model time | For a Claude run, compare model time in milliseconds with its API request events. |
| Refusals by rule | Compare each rule count with the run's refusal events. Expect no data if the run had no refusals. |
| Codex turns and tool spans | For a Codex run, compare turn and tool spans with the traces in Tempo. |

Use the harness and the source events to assess an empty panel. For example, Claude token panels can be empty for a Codex run, and the Bazel panels for the selected run can be empty when it sent no invocation summaries. If the picker omits a completed run that appears in Loki within the range, record the picker failure and identify which panels you could review.

## Record the review

Open one Defect issue per panel with bad data. Include the exact panel title, the run name, the time range, what appeared, and what the source data showed. Omit hostnames, private paths, and raw logs from public issues.

Comment on the tracking epic with the run name, the UTC range, and a list of the bad panels with their Defect links. State whether any panels were unavailable. If all applicable panels agreed with the source data, record that result explicitly.
