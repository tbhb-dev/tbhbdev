# Workflow worker

The worker runs the Temporal workflows of the factory.
Build it with `bazelisk build //factory/workflow-worker/cmd/tbhbdev-workflow-worker`.
Run its tests with `bazelisk test --config=ci //factory/workflow-worker/...`.

Set the Temporal address with `-address`, the namespace with `-namespace` and the task queue with `-task-queue`.
Without a Transport Layer Security (TLS) flag, the worker connects in plaintext.
Use `-tls-ca`, `-tls-cert`, `-tls-key` and `-tls-server-name` to connect over TLS.
