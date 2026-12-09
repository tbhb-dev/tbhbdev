# Host health

<!-- cspell:words healthz readyz -->

The worker polls the shared `host-health` task queue and the `host-health-<host>` task queue in the `host-health` namespace.
Choose the host with the required `-host` flag.
Build it with `bazelisk build //factory/host-health/cmd/host-health`.
Run its tests with `bazelisk test --config=ci //factory/host-health/...`.

Set the Temporal address with `-address`. It defaults to `localhost:7233`.
Without a Transport Layer Security (TLS) flag, the worker connects in plaintext.
For `-tls-ca`, use the certificate authority file for the frontend in Privacy-Enhanced Mail (PEM) format.
Supply the client certificate and key together with `-tls-cert` and `-tls-key`.
Each handshake reloads the certificate and key from disk. Renewed certificates take effect on reconnect.

A retry builds fresh workers every 5 seconds until the Temporal server answers.
`-health-address` sets the loopback address that serves `/healthz` and `/readyz`. It defaults to `127.0.0.1:8080`.
`/healthz` answers 200 while the process runs. `/readyz` answers 200 only while both queue workers poll, and 503 otherwise.

On a stop signal, the worker fails readiness and drains within 30 seconds. Then it exits with status 0.
Exit status 1 indicates a failure, and status 2 indicates a usage error.

## Client certificate

`host-health certificate status -host NAME -state-dir DIR -root FILE` reads `client.crt` and `client.key` in the state folder and exits 0 after it prints one word:
`valid`, `missing`, `expired`, or `wrong`.
`wrong` means the key does not match the leaf, the chain does not verify against the root alone, or the leaf carries the URI of another host.

Licensed under the [Apache License 2.0](../../LICENSE).
