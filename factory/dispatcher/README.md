# Dispatcher

The dispatcher is a service skeleton with three commands.

- `serve` answers `GET /healthz` and `GET /readyz`. It drains on SIGINT or SIGTERM.
- `healthcheck` requests `/healthz` and fails if the response is unavailable or unhealthy.
- `version` prints the build version.

Both health commands accept `--listen`, which defaults to `127.0.0.1:8080` and requires a loopback IP address with a port. The service uses the shared factory command and output packages.

Build the binary with `bazelisk build //factory/dispatcher/cmd/tbhbdev-dispatcher`. Build the Linux image index with `bazelisk build //factory/dispatcher/container:image_multiarch`.

## Routing

`internal/domain/route` applies a routing table to one stored event. Each matching rule ends done, parked or pending, and the event is acknowledged only when no rule is pending. A pending rule asks for redelivery with a backoff of 1 second doubling to 5 minutes. A parked rule is recorded through the `Parks` port and skipped on redelivery. A rule that is not live, or any rule while the dispatcher is off, logs its decision and makes no Temporal call. The workflow input carries routing fields only, never the payload, and stays under 8 KiB.

The package takes its Temporal client and park store as ports. The `serve` command does not consume `EVENTS` yet.
