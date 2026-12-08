# Host health

The worker polls the `host-health` and `host-health-<host>` task queues in the `host-health` namespace.
Build it with `bazelisk build //factory/host-health/cmd/host-health`.
Run its tests with `bazelisk test --config=ci //factory/host-health/...`.

Every setting is a flag: `-host` (required), `-address`, `-retry`, `-tls-dir` and `-tls-server-name`.
The Temporal frontend requires client certificates, so a deployment sets both TLS flags.
`-tls-dir DIR` names a directory with `ca.pem`, `client.pem` (the host-health client leaf) and `client-key.pem`, and `-tls-server-name NAME` is the name the frontend certificate must match.
The worker reads the client key pair on every new connection, so a rotated leaf takes effect without a restart.
Setting only one TLS flag is a usage error, and unreadable TLS material fails the worker.
With neither flag the worker connects without TLS, for local development.
The worker builds fresh workers every `-retry` interval while Temporal is unreachable, and a stop signal drains them for up to 25 seconds before exit status 0.
Exit status 1 is a failure and 2 is a usage error.

Licensed under the [Apache License 2.0](../../LICENSE).
