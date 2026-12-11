# Events service

A walking skeleton for the events service, built as `tbhbdev-events`. It runs without NATS, Postgres, or a registry.

- `serve` answers `GET /healthz` and `GET /readyz`, and drains on `SIGINT` or `SIGTERM`.
- `healthcheck` requests `/healthz` of a running `serve` and exits 1 on failure.
- `version` prints the build version, or `{"version": ...}` with `--json`.

Listen address: `--listen` or `TBHBDEV_EVENTS_LISTEN`, default `:8080`.

The leaves run on the shared factory support packages: `command` builds the root, `errs` maps errors to exit codes, and `output` writes results and diagnostics.

The JetStream adapter provisions the `EVENTS` and `PARKED` streams and the `events-state` bucket. It publishes each verified request body unchanged on `events.<provider>.<event>`, with the delivery metadata (`Event-Provider`, `Event-Name`, `Event-Delivery`, `Event-Received-At`, `Event-Signature-Verified`, `Event-Body-SHA256`) in headers and `<provider>:<delivery>` as the message ID. A repeat with the same body succeeds, another body fails with `ErrBodyConflict`, and an unacknowledged publish fails after five seconds. A body over 26 MiB less a 64 KiB header reserve fails with `ErrStoreLimit`, and the server's `max_payload` must be at least 26 MiB. The GitHub handler accepts a signature made with the organization hook's secret or the App hook's secret, which must differ. `serve` leaves it unused for now.

Layers and their import contract: `.go-arch-lint.yml`.

The `release-components` workflow builds `//factory/events/container:image_multiarch` for each new events release and pushes the image by digest. It attaches `release-image.json` with the digest and the hash of `ops/apps/events/compose.yaml`. Enable events releases by including `factory/events` in `RELEASE_COMPONENTS`.

Build it with `bazelisk build //factory/events/cmd/tbhbdev-events`.

Other modules import `envelope`, which defines the event envelope, its subject and delivery key, the headers, the size limits, the event check, the GitHub event and delivery patterns, and the body hash. Its imports are all standard library.
