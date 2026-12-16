# Read one agent run in Grafana

Use Grafana with Viewer access. Open **Dashboards**, then **Agents**, then **Run inside**. Start with the last seven days and use **Run** to select one completed run. Prefer a run with Bazel activity and a known outcome. Keep the same run selected throughout the review.

Set an absolute time range that includes the run from setup through its end record. Include full days around the run when checking the daily fleet panels. Record the selected run name and the range in Coordinated Universal Time (UTC) so another maintainer can reproduce the review.

To find the run's start and end timestamps, open Grafana Explore and select Loki. Replace `RUN_NAME` with the selected run name in this query.

```text
{service_name="tbhbdev-run-host"} | json | run="RUN_NAME" | line_format "{{.tbhb_record}}"
```

## Review the panels

Open **Inspect** > **Data** to see a panel's results. In Grafana Explore, compare them with the underlying Loki events or Tempo spans for the same run and range. For a fleet panel, include every run in the range.

| Panel | What to check |
| --- | --- |
| How the run ended | Match the exit code and end reason to the end record. Check any published branch and PR. A clean exit can have an empty reason. |
| Phase seconds | Compare setup, model, and publication seconds with the run's end record. |
| Seconds to first push | Check that the phase means describe time up to first push for runs that pushed a branch. |
| Pushes and PRs | Count ended runs that pushed a branch and ended runs that opened a PR. |
| Lost runs by reason | Compare reason counts with lost runs in the range. The chart can be empty in a range without lost-run end records. |
| Exit codes | Count end records by exit code. |
| Bazel invocations | Check that the selected run's invocation summaries appear with their targets, class, timing, actions, and cache hits. |
| Bazel cache hits and misses | Add the hit and miss counts from the selected run's invocation summaries and compare the totals. |
| Bazel wide commands per day | Compare the daily count with fleet invocations of class `wide`. |
| Bazel cache hit share | For days with cache lookups, compare the daily share with hits divided by hits plus misses. |
| Tool calls | For a Claude run, compare the recorded shell calls and their exit codes and output sizes. |
| Claude turn tokens | For a Claude run, compare input, output, and cache-read tokens with its API request events. |
| Claude turn model time | For a Claude run, compare model time in milliseconds with its API request events. |
| Refusals by rule | Compare each rule count with the run's refusal events. The chart can be empty if the run completed without refusals. |
| Codex turns and tool spans | For a Codex run, compare turn and tool spans with the traces in Tempo. |

Use the harness and the source events to assess an empty panel. A Codex run can leave the Claude token panels empty, and a run without invocation summaries can leave the Bazel panels empty. If the picker omits a completed run that appears in Loki within the range, record the picker failure and identify which panels you could review.

## Record the review

Open one Defect issue per panel with bad data. Include the exact panel title, the run name, the time range, what appeared, and what the source data showed. Omit hostnames, private paths, and raw logs from public issues.

Comment on the tracking epic with the run name, the UTC range, and a list of the bad panels with their Defect links. State whether any panels were unavailable. If all applicable panels agreed with the source data, record that result explicitly.

## Review of the December 13 run

`tbhbdev-2722-ci-fc04` exited cleanly after publishing a pull request. To include setup and exit, the review used `2026-12-13T04:35Z` through `2026-12-13T05:15Z`. Daily fleet checks covered December 12 and 13 in UTC. [Published pull request](https://github.com/tbhb-dev/tbhbdev/pull/2722)

Grafana returned HTTP 404 for the deployed dashboard. A local copy from `3cf3a4b96` used live Loki and Tempo data. Loki stores run IDs as structured metadata, which the Run picker's label-values query misses. Supplying the run ID let the panel review proceed.

| Panel | Difference from the source | How to reproduce |
| --- | --- | --- |
| Seconds to first push | The setup bar showed 390.35 seconds, the sum across five runs that pushed. The mean was 78.07 seconds. The model and publication bars also showed sums. | Filter the Loki end records in the run window to entries with a published branch. Average each phase across those entries and compare the result with its bar. |
| Lost runs by reason | The panel counted 46 clean exits under `ok`. Loki had no lost runs in the review window. | Open the chart for the run window and compare the reason counts with the fleet's Loki end records. Expect an empty chart when every run ended cleanly. |
| Bazel cache hit share | The daily range query returned HTTP 502. The selected run's invocation rows alone contained 8,334 hits and 2,603 misses. | Use the two daily fleet windows and inspect the query response. For each day, sum hits and misses across all Bazel invocation records and divide the hits by that day's total lookups. |
| Codex turns and tool spans | The panel showed six spans across two traces. The same TraceQL search returned 131 spans after raising the spans-per-set limit. | Copy the panel's TraceQL query to Explore. Keep the run and time range fixed, then repeat the search with a higher span limit per span set. |

The end, phase, push and PR, exit code, Bazel invocation, Bazel cache totals, and Bazel wide command panels matched their sources. Tool calls, both Claude panels, and Refusals by rule had no matching events for this run.

### Publish the findings

GitHub denied access to the organization issue fields needed to create the Defects. The issue tool also reported a pending comment write on the epic. Once those writes are available, file one Defect from each row and add its link next to the corresponding panel in this comment. [Tracking epic](https://github.com/tbhb-dev/tbhbdev/issues/934)

> Reviewed `tbhbdev-2722-ci-fc04` from `2026-12-13T04:35Z` through `2026-12-13T05:15Z`. **Seconds to first push** and **Lost runs by reason** disagreed with Loki. **Bazel cache hit share** failed. **Codex turns and tool spans** omitted spans. Grafana returned HTTP 404 for the deployed dashboard, and the Run picker omitted the run.
