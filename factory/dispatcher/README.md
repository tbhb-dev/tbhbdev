# Dispatcher

The dispatcher consumes GitHub deliveries from the JetStream `EVENTS` stream.

- `serve` runs the durable consumer and answers `GET /healthz` and `GET /readyz`. It drains on SIGINT or SIGTERM.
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

Set `TBHBDEV_DISPATCHER_MODE=live`, `TBHBDEV_DISPATCHER_NATS_URL`, and `TBHBDEV_DISPATCHER_RULES_FILE` to run the consumer. Use `TBHBDEV_DISPATCHER_CONSUMER` to override the `dispatcher` durable and `TBHBDEV_DISPATCHER_NATS_CREDS_FILE` for file credentials. The default `off` mode serves health probes and leaves deliveries pending.

Set `TBHBDEV_DISPATCHER_TEMPORAL_ADDRESS`, `TBHBDEV_DISPATCHER_TEMPORAL_NAMESPACE`, and `TBHBDEV_DISPATCHER_TEMPORAL_QUEUE` for a worker on a local Temporal dev server.

Temporal request IDs include the namespace, provider, delivery ID, and rule name. Start rules use stable workflow IDs and reject reopening a completed workflow. Keep closed executions in the Temporal namespace for at least as long as their deliveries can be redelivered from `EVENTS`.

## Parked events

`parked list --nats-url <url> --creds <file>` reads the park records that the dispatcher wrote to `PARKED` and prints each one's event sequence, rule, and redacted error, ordered by sequence. `--rule <name>` lists one rule's records. The command connects to NATS with the credentials file and doesn't use a local socket.
