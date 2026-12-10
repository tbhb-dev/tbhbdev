# Events service

The `tbhbdev-events` binary is the walking skeleton of the events service. It needs no NATS, Postgres, or registry.

It has three leaves:

- `serve` answers `GET /healthz` and `GET /readyz`, and drains on `SIGINT` or `SIGTERM`. It exits 0 after a clean drain.
- `healthcheck` requests `/healthz` of a running `serve` and exits 1 if it fails.
- `version` prints the build version.

Set the listen address with `-listen` or `TBHBDEV_EVENTS_LISTEN`. It defaults to `:8080`.

The module has four layers: `cmd` and `internal/cli` wire the process, `internal/cmd` holds one package per leaf, `internal/adapters` holds the HTTP implementation, and `internal/domain` holds the readiness state. `.go-arch-lint.yml` is the import contract.

Build it with `bazelisk build //factory/events/cmd/tbhbdev-events`.
