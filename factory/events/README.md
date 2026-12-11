# Events service

A walking skeleton for the events service, built as `tbhbdev-events`. It runs without NATS, Postgres, or a registry.

- `serve` answers `GET /healthz` and `GET /readyz`, and drains on `SIGINT` or `SIGTERM`.
- `healthcheck` requests `/healthz` of a running `serve` and exits 1 on failure.
- `tail` prints the headers of the stored events through an ordered consumer: sequence, subject, delivery key and body hash, or one JSON object each with `--json`. `--provider` and `--event` build the subject filter with `envelope.Filter`, `--from` takes a stream sequence or a timestamp such as 2026-12-10T00:00:00Z, and `--follow` keeps waiting for new events. It reads as the `reader` user: `--server` or `TBHBDEV_EVENTS_NATS_URL`, and `--creds` or `TBHBDEV_EVENTS_NATS_CREDS`.
- `version` prints the build version, or `{"version": ...}` with `--json`.

Listen address: `--listen` or `TBHBDEV_EVENTS_LISTEN`, default `:8080`.

The leaves run on the shared factory support packages: `command` builds the root, `errs` maps errors to exit codes, and `output` writes results and diagnostics.

The JetStream adapter provisions the `EVENTS` and `PARKED` streams and the `events-state` bucket, and stores each event once, keyed by its delivery ID with the body hash in a header. A repeat with the same body succeeds, another body fails with `ErrBodyConflict`, and an unacknowledged publish fails after five seconds. `serve` leaves it unused for now.

Layers and their import contract: `.go-arch-lint.yml`.

The `release-components` workflow builds `//factory/events/container:image_multiarch` for each new events release and pushes the image by digest. It attaches `release-image.json` with the digest and the hash of `ops/apps/events/compose.yaml`. Enable events releases by including `factory/events` in `RELEASE_COMPONENTS`.

Build it with `bazelisk build //factory/events/cmd/tbhbdev-events`.

Other modules import `envelope`, which defines the event envelope, its subject and delivery key, the event check, the GitHub event and delivery patterns, and the body hash. Its imports are all standard library.
