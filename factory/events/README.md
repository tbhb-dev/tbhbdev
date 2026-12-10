# Events service

A walking skeleton for the events service, built as `tbhbdev-events`. It runs without NATS, Postgres, or a registry.

- `serve` answers `GET /healthz` and `GET /readyz`, and drains on `SIGINT` or `SIGTERM`.
- `healthcheck` requests `/healthz` of a running `serve` and exits 1 on failure.
- `version` prints the build version, or `{"version": ...}` with `--json`.

Listen address: `--listen` or `TBHBDEV_EVENTS_LISTEN`, default `:8080`.

`serve` requires repository patterns in `TBHBDEV_EVENTS_REPOSITORIES`, which `--repositories` overrides.
Use a comma-separated list of `owner/name` patterns, such as `tbhb-dev/*,!tbhb-dev/*-spike`.
The webhook adapter skips repositories outside the list or covered by any exclusion and passes through organization events without a repository.
The running server currently exposes health probes. Webhook listener and store wiring is pending.

The leaves run on the shared factory support packages: `command` builds the root, `errs` maps errors to exit codes, and `output` writes results and diagnostics.

Layers and their import contract: `.go-arch-lint.yml`.

The `release-components` workflow builds `//factory/events/container:image_multiarch` for each new events release and pushes the image by digest. It attaches `release-image.json` with the digest and the hash of `ops/apps/events/compose.yaml`. Enable events releases by including `factory/events` in `RELEASE_COMPONENTS`.

Build it with `bazelisk build //factory/events/cmd/tbhbdev-events`.

Other modules import `envelope`, which defines the event envelope, its subject and delivery key, the event check, the GitHub event and delivery patterns, and the body hash. Its imports are all standard library.
