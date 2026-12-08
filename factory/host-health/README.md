# Host health

The worker polls the `host-health` and `host-health-<host>` task queues in the `host-health` namespace.
Build it with `bazelisk build //factory/host-health/cmd/host-health`.
Run its tests with `bazelisk test --config=ci //factory/host-health/...`.

Every setting is a flag: `-host` (required), `-address`, `-tls-ca`, `-tls-cert` and `-tls-key`.
The deployed Temporal frontend requires client certificates, so against it the worker needs a client leaf:
set `-tls-cert` and `-tls-key` together, and `-tls-ca` to the CA file that signs the frontend.
The worker reloads the key pair on every new connection, so a renewed leaf needs no restart.
With none of the three flags the worker connects in plaintext, as the dev-server test and local runs do.
A stop signal ends the worker with exit status 0.
Exit status 1 is a failure and 2 is a usage error.

Licensed under the [Apache License 2.0](../../LICENSE).
