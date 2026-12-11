# Dispatcher

The dispatcher is a service skeleton with three commands.

- `serve` answers `GET /healthz` and `GET /readyz`. It drains on SIGINT or SIGTERM.
- `healthcheck` requests `/healthz` and fails if the response is unavailable or unhealthy.
- `version` prints the build version.

Both health commands accept `--listen`, which defaults to `127.0.0.1:8080` and requires a loopback IP address with a port. The service uses the shared factory command and output packages.

Build the binary with `bazelisk build //factory/dispatcher/cmd/tbhbdev-dispatcher`. Build the Linux image index with `bazelisk build //factory/dispatcher/container:image_multiarch`.

## Routing

`internal/domain/route` applies a routing table to one stored event. Each matching rule finishes, parks, or stays pending.

- The dispatcher acknowledges an event once every rule has finished or parked.
- A pending rule makes the dispatcher redeliver the whole event. The delay doubles from 1 second to 5 minutes.
- The `Parks` port records a parked rule, and redelivery skips that rule.
- A rule without `Live`, and every rule while the dispatcher is off, logs its decision and doesn't call Temporal.
- The workflow input holds routing fields only, stays under 8 KiB, and never includes the payload.

The package takes its Temporal client and park store as ports. The `serve` command doesn't consume `EVENTS` yet.
