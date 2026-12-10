# Events service

The `tbhbdev-events` binary is the walking skeleton of the events service, and it runs without NATS, Postgres, or a registry.

Three leaves make up the binary:

- `serve` answers `GET /healthz` and `GET /readyz`, and drains on `SIGINT` or `SIGTERM`. A clean drain exits 0.
- `healthcheck` requests `/healthz` of a running `serve` and exits 1 on failure.
- `version` prints the build version.

Set the listen address with `-listen` or `TBHBDEV_EVENTS_LISTEN`; the default is `:8080`.

Four layers organize the module. `cmd` and `internal/cli` wire the process, `internal/cmd` has one package per leaf, `internal/adapters` serves HTTP, and `internal/domain` defines the readiness state. `.go-arch-lint.yml` is the import contract.

Build with `bazelisk build //factory/events/cmd/tbhbdev-events`.

The `release-events` workflow builds the image from `//factory/events/container:image_multiarch`, pushes it to `ghcr.io/tbhb-dev/tbhbdev-events` by digest, and prints the digest in the run log.
