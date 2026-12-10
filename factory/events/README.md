# Events service

The `tbhbdev-events` binary is the walking skeleton of the events service. It runs without NATS, Postgres, or a registry.

It has three leaves:

- `serve` answers `GET /healthz` and `GET /readyz`, and drains on `SIGINT` or `SIGTERM`. A clean drain exits 0.
- `healthcheck` requests `/healthz` of a running `serve` and exits 1 on failure.
- `version` prints the build version.

Set the listen address with `-listen` or `TBHBDEV_EVENTS_LISTEN`. It defaults to `:8080`.

The module has four layers. `cmd` and `internal/cli` wire the process. `internal/cmd` has one package per leaf. `internal/adapters` serves HTTP, and `internal/domain` defines the readiness state. `.go-arch-lint.yml` is the import contract.

Build it with `bazelisk build //factory/events/cmd/tbhbdev-events`.

Other modules import `envelope`, which defines the event envelope, its subject and delivery key, the event check, the GitHub event and delivery patterns, and the body hash. Its imports are all standard library.
