# Dispatcher

The dispatcher is a service skeleton with three commands.

- `serve` answers `GET /healthz` and `GET /readyz`. It drains on SIGINT or SIGTERM.
- `healthcheck` requests `/healthz` and fails if the response is unavailable or unhealthy.
- `version` prints the build version.

Both health commands accept `--listen`, which defaults to `127.0.0.1:8080` and requires a loopback IP address with a port. The service uses the shared factory command and output packages.

Build the binary with `bazelisk build //factory/dispatcher/cmd/tbhbdev-dispatcher`. Build the Linux image index with `bazelisk build //factory/dispatcher/container:image_multiarch`.
