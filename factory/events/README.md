# Events service

A walking skeleton for the events service, built as `tbhbdev-events`. It runs without NATS, Postgres, or a registry.

- `serve` answers `GET /healthz` and `GET /readyz`, and drains on `SIGINT` or `SIGTERM`.
- `healthcheck` requests `/healthz` of a running `serve` and exits 1 on failure.
- `version` prints the build version, or `{"version": ...}` with `--json`.

Listen address: `--listen` or `TBHBDEV_EVENTS_LISTEN`, default `:8080`.

`serve` can start without repository patterns while webhook wiring is pending.
Use `TBHBDEV_EVENTS_REPOSITORIES` or `--repositories` to supply a comma-separated list of `owner/name` patterns, such as `tbhb-dev/*,!tbhb-dev/*-spike`.
An explicit `--repositories` value overrides the environment, and `serve` checks any nonempty list at startup.
The adapter acknowledges and logs deliveries from repositories that fall outside the list or match an exclusion.
Organization events without a repository pass through.

The leaves run on the shared factory support packages: `command` builds the root, `errs` maps errors to exit codes, and `output` writes results and diagnostics.

The JetStream adapter provisions the `EVENTS` and `PARKED` streams and the `events-state` bucket, and stores each event once, keyed by its delivery ID with the body hash in a header. A repeat with the same body succeeds, another body fails with `ErrBodyConflict`, and an unacknowledged publish fails after five seconds. `serve` leaves it unused for now.

Layers and their import contract: `.go-arch-lint.yml`.

The `release-components` workflow builds `//factory/events/container:image_multiarch` for each new events release and pushes the image by digest. It attaches `release-image.json` with the digest and the hash of `ops/apps/events/compose.yaml`. Enable events releases by including `factory/events` in `RELEASE_COMPONENTS`.

Build it with `bazelisk build //factory/events/cmd/tbhbdev-events`.

Other modules import `envelope`, which defines the event envelope, its subject and delivery key, the event check, the GitHub event and delivery patterns, and the body hash. Its imports are all standard library.
