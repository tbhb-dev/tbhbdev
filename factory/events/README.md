# Events service

A walking skeleton for the events service, built as `tbhbdev-events`. NATS, Postgres, and a registry are not needed to run it.

- `serve` answers `GET /healthz` and `GET /readyz`, and drains on `SIGINT` or `SIGTERM`.
- `healthcheck` requests `/healthz` of a running `serve` and exits 1 on failure.
- `version` prints the build version.

Listen address: `-listen` or `TBHBDEV_EVENTS_LISTEN`, default `:8080`.

Layers and their import contract: `.go-arch-lint.yml`.

Image: `//factory/events/container:image_multiarch`, pushed to `ghcr.io/tbhb-dev/tbhbdev-events` by digest through the `release-events` workflow, which logs the digest.
