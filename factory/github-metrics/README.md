# GitHub activity metrics

A Go service that turns GitHub pull request and issue activity into
OpenTelemetry traces and metrics.

## Issue import cutover

After the bulk import succeeds, run `date -u +%Y-%m-%dT%H:%M:%SZ` to capture
the completion time. Set `GITHUB_ISSUE_IMPORT_EPOCH` to that value in the
receiver's deployment environment and redeploy the receiver. Keep the same
value on later deploys.

Issue metrics start when this setting is present. They count deliveries for
issues created strictly after the epoch and measure cycle time from creation
to the first recorded close. The GitHub activity dashboard marks the epoch
using the timestamp the receiver exports.

See the [architecture](../docs/architecture/github-metrics/README.md), the
[reconciler backfill design](docs/design/reconciler-backfill.md), and the
[repository instructions](../../AGENTS.md).

Build the service and run its tests from the repository root.

```sh
bazelisk build //factory/github-metrics/cmd/github-metrics
bazelisk test --config=ci //factory/github-metrics/...
```

Licensed under Apache-2.0.
