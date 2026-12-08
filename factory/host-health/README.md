# Host health

The worker polls the `host-health` and `host-health-<host>` task queues in the `host-health` namespace.
Build it with `bazelisk build //factory/host-health/cmd/host-health`.
Run its tests with `bazelisk test --config=ci //factory/host-health/...`.

Every setting is a flag: `-host` (required), `-address`, `-tls-ca`, `-tls-cert` and `-tls-key`.
Without a TLS flag the worker connects in plaintext.
`-tls-ca` names the PEM file of the CA that signed the frontend.
`-tls-cert` and `-tls-key` name the client leaf and must be given together.
The worker reads the leaf again on every handshake, so a renewed leaf needs no restart.
A stop signal ends the worker with exit status 0.
Exit status 1 is a failure and 2 is a usage error.

Licensed under the [Apache License 2.0](../../LICENSE).
