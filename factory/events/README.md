# Events service

A walking skeleton for the events service, built as `tbhbdev-events`. It runs without NATS, Postgres, or a registry.

- `serve` answers `GET /healthz` and `GET /readyz`, and drains on `SIGINT` or `SIGTERM`.
- `healthcheck` requests `/healthz` of a running `serve` and exits 1 on failure.
- `version` prints the build version, or `{"version": ...}` with `--json`.

Listen address: `--listen` or `TBHBDEV_EVENTS_LISTEN`, default `:8080`.

The commands run on the shared factory support packages: `command` builds the root, `errs` maps errors to exit codes, and `output` writes results and diagnostics. The events service does not start subprocesses or export telemetry yet.

Layers and their import contract: `.go-arch-lint.yml`.

Image: `//factory/events/container:image_multiarch`, pushed to `ghcr.io/tbhb-dev/tbhbdev-events` by digest through the `release-events` workflow, which logs the digest.

Build it with `bazelisk build //factory/events/cmd/tbhbdev-events`.

Other modules import `envelope`, which defines the event envelope, its subject and delivery key, the event check, the GitHub event and delivery patterns, and the body hash. Its imports are all standard library.
