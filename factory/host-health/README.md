# Host health

The worker polls the `host-health` and `host-health-<host>` task queues in the `host-health` namespace.
Build it with `bazelisk build //factory/host-health/cmd/host-health`.
Run its tests with `bazelisk test --config=ci //factory/host-health/...`.

Every setting is a flag: `-host` (required) and `-address`.
A stop signal ends the worker with exit status 0.
Exit status 1 is a failure and 2 is a usage error.

Licensed under the [Apache License 2.0](../../LICENSE).
