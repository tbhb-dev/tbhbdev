# Dispatcher

The dispatcher is a service skeleton with three commands.

- `serve` answers `GET /healthz` and `GET /readyz`. It drains on SIGINT or SIGTERM.
- `healthcheck` requests `/healthz` and fails if the response is unavailable or unhealthy.
- `version` prints the build version.

Both health commands accept `--listen`, which defaults to `127.0.0.1:8080` and requires a loopback IP address with a port. The service uses the shared factory command and output packages.

Build the binary with `bazelisk build //factory/dispatcher/cmd/tbhbdev-dispatcher`. Build the Linux image index with `bazelisk build //factory/dispatcher/container:image_multiarch`.

## Routing

`internal/domain/route` applies a routing table to one stored event. Each matching rule ends done, parked, or pending.

- The dispatcher acknowledges an event when every rule is done or parked.
- A pending rule makes the dispatcher redeliver the whole event, with a backoff that doubles from 1 second to 5 minutes.
- The `Parks` port records a parked rule, and redelivery skips it.
- A rule with `Live` unset, or any rule while the dispatcher is off, logs its decision and makes no Temporal call.
- The workflow input carries routing fields, stays under 8 KiB, and never holds the payload.

The package takes its Temporal client and park store as ports. The `serve` command doesn't consume `EVENTS` yet.
