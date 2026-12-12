# Events service

The events service is built as `tbhbdev-events`. It accepts signed GitHub webhooks and archives them to Postgres through JetStream.

- `serve` answers `GET /healthz` and `GET /readyz`, and drains on `SIGINT` or `SIGTERM`.
- `healthcheck` requests `/healthz` of a running `serve` and exits 1 on failure.
- `version` prints the build version, or `{"version": ...}` with `--json`.

Listen address: `--listen` or `TBHBDEV_EVENTS_LISTEN`, default `:8080`.

`serve` can start without repository patterns. With an empty list, only deliveries without a repository pass through.
Use `TBHBDEV_EVENTS_REPOSITORIES` or `--repositories` to supply a comma-separated list of `owner/name` patterns, such as `tbhb-dev/*,!tbhb-dev/*-spike`.
An explicit `--repositories` value overrides the environment, and `serve` checks any nonempty list at startup.
The adapter acknowledges and logs deliveries from repositories that fall outside the list or match an exclusion.
Organization events without a repository pass through.

The leaves run on the shared factory support packages: `command` builds the root, `errs` maps errors to exit codes, and `output` writes results and diagnostics.

The JetStream adapter publishes each verified request body unchanged on `events.<provider>.<event>`, with the delivery metadata in headers and `<provider>:<delivery>` as the message ID. A repeat with the same body succeeds, another body fails with `ErrBodyConflict`, and an unacknowledged publish fails after five seconds. A body over 26 MiB less a 64 KiB header reserve fails with `ErrStoreLimit`, and the server's `max_payload` must be at least 26 MiB.

## Webhooks and archive

- Provision the JetStream `EVENTS` stream before starting the gateway. Set `TBHBDEV_EVENTS_NATS_URL` to enable intake and archiving, and supply `TBHBDEV_EVENTS_NATS_JWT` and `TBHBDEV_EVENTS_NATS_SEED` for the NATS login. With no NATS URL, `serve` exposes health probes only.
- Supply the signing secret for `POST /webhooks/github` in `TBHBDEV_EVENTS_GITHUB_SECRET`.
- Apply the [events migration](internal/adapters/archive/0001_events.sql) as `gateway_owner` in the `gateway` database. Set `TBHBDEV_EVENTS_DATABASE_URL_FILE` to a file containing the connection URL for `gateway_app` on that database.

Intake acknowledges a webhook after JetStream stores it. The durable `archive` consumer inserts one row per provider and delivery ID, then acknowledges the JetStream message. Failed writes are retried within the stream's retention window.

Layers and their import contract: `.go-arch-lint.yml`.

The `release-components` workflow builds `//factory/events/container:image_multiarch` for each new events release and pushes the image by digest. It attaches `release-image.json` with the digest and the hash of `ops/apps/events/compose.yaml`. Enable events releases by including `factory/events` in `RELEASE_COMPONENTS`.

Build it with `bazelisk build //factory/events/cmd/tbhbdev-events`.

Other modules import `envelope`, which defines the event envelope, its subject and delivery key, the headers, the size limits, the event check, the GitHub event and delivery patterns, and the body hash. Its imports are all standard library.
