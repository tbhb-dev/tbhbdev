# Host health

This worker polls the `host-health` and `host-health-<host>` task queues in the `host-health` namespace.
Build it with `bazelisk build //factory/host-health/cmd/host-health`.
Run its tests with `bazelisk test --config=ci //factory/host-health/...`.

Every setting is a flag: `-host` (required), `-address`, `-tls-ca`, `-tls-cert` and `-tls-key`.
Against the deployed Temporal frontend, which requires client certificates, give the worker a client leaf.
Set `-tls-cert` and `-tls-key` together, and point `-tls-ca` at the CA file that signs the frontend.
Every new connection reloads the key pair, which lets a renewed leaf take effect without a restart.
With none of the three flags the worker connects in plaintext, as the dev-server test and local runs do.
A stop signal ends the worker with exit status 0.
Exit status 1 is a failure and 2 is a usage error.

Licensed under the [Apache License 2.0](../../LICENSE).
