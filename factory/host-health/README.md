# Host health

The worker polls the shared `host-health` task queue in the `host-health` namespace. The `host-health-<host>` queue is a follow-up.
Build it with `bazelisk build //factory/host-health/cmd/host-health`.
Run its tests with `bazelisk test --config=ci //factory/host-health/...`.

Every setting is a flag: `-host` (required), `-address`, `-retry`, `-tls-dir` and `-tls-server-name`.
A deployment sets both certificate flags: the Temporal frontend requires client certificates.
`-tls-dir DIR` names a directory with `ca.pem`, `client.pem` (the host-health client leaf) and `client-key.pem`.
`-tls-server-name NAME` is the name the frontend certificate must match.
Each new connection reads the client key pair again. A rotated leaf takes effect without a restart.
One flag without the other is a usage error, and unreadable certificate material fails the worker.
With neither flag, the worker connects in plain text for local development.
The worker builds a fresh worker every `-retry` interval while Temporal is unreachable, and a stop signal drains them for up to 25 seconds before exit status 0.
Exit status 1 is a failure and 2 is a usage error.

Licensed under the [Apache License 2.0](../../LICENSE).
