# Host health

<!-- cspell:words healthz readyz -->

The worker polls the shared `host-health` task queue and the `host-health-<host>` task queue in the `host-health` namespace.
Choose the host with the required `--host` flag. Flags take the double-dash form, and the single-dash form no longer parses.
Build it with `bazelisk build //factory/host-health/cmd/host-health`.
Run its tests with `bazelisk test --config=ci //factory/host-health/...`.

Set the Temporal address with `--address`. It defaults to `localhost:7233`.
Without a Transport Layer Security (TLS) flag, the worker connects in plaintext.
For `--tls-ca`, use the certificate authority file for the frontend in Privacy-Enhanced Mail (PEM) format.
Supply the client certificate and key together with `--tls-cert` and `--tls-key`.
Each handshake reloads the certificate and key from disk. Renewed certificates take effect on reconnect.

`--renew-url` and `--renew-root` turn on renewal. They need `--tls-cert` and `--tls-key`.
The worker computes the renewal time at two-thirds of the leaf lifetime from the loaded leaf, and renews at once when it starts past that time.
It posts to the renew endpoint with the current leaf as its client certificate, and the endpoint returns the leaf and then the intermediate in PEM format.
The worker verifies the chain against the `--renew-root` file alone and checks the leaf URI and key.
Then it replaces the `--tls-cert` file in one rename. When a check fails, the worker drops the chain and keeps the old file. It retries every 10 minutes.
The log shows the leaf expiry time and never shows key material.

A retry builds fresh workers every 5 seconds until the Temporal server answers.
`--health-address` sets the loopback address that serves `/healthz` and `/readyz`. It defaults to `127.0.0.1:8080`.
`/healthz` answers 200 while the process runs. `/readyz` answers 200 only while both queue workers poll, and 503 otherwise.

On a stop signal, the worker fails readiness and drains within 30 seconds. Then it exits with status 0.
Exit status 1 indicates an ordinary failure, and status 2 indicates a usage error or interruption.

The shared queue runs the `HostHealthSweep` workflow. It asks each host once on that host's queue.
An ask has 20 seconds to start and 15 seconds to run, with one attempt.
The sweep completes with one outcome per host, including a host that doesn't answer.
`host-health schedule apply --hosts a,b` creates or updates the Schedule `host-health-sweep`. The Schedule starts the sweep every minute and skips a run that overlaps. A run stops after 50 seconds.
The command prints each host that the previous Schedule listed and the new list leaves out.
`--path` names the path whose disk each host reads. It defaults to `/`. The command takes the same `--address` and TLS flags as the worker.

Each worker checks TCP reachability to port 22 on each host in the sweep. A connection or a refusal indicates reachability.
The disk check requires the sweep path and every `--disk-mount DIR` path to name a mount with less than 90% disk usage.
The memory check passes when at least 5% of memory is available. Disk and memory readings support Linux and macOS.

Set `--otel-endpoint` to the OpenTelemetry collector's HTTP or HTTPS base URL to enable metric export.
The worker exports the last successful timestamp for each host and check every 30 seconds by default.
Use `--otel-interval` to change the interval.

## Client certificate

`host-health certificate status --host NAME --state-dir DIR --root FILE` reads `client.crt` and `client.key` in the state folder and exits 0 after it prints one word:
`valid`, `missing`, `expired`, or `wrong`.
`wrong` means a mismatched key, a chain that fails to verify against the root alone, or a leaf for the URI of another host.

Licensed under the [Apache License 2.0](../../LICENSE).

## Release

The `host-health-release` job in the CI workflow builds the worker for `linux` and macOS on `amd64` and `arm64`.
Each asset `host-health_<os>_<arch>` has a `host-health_<os>_<arch>.sha256` checksum file, which `sha256sum --check` reads.
Dispatch the workflow on main with `component` set to `host-health`. Only that job runs, and the skeleton draft stays untouched. A rehearsal builds and checks the assets on the runner. It leaves the release and the tag alone, so a later publish from a newer commit isn't blocked. Set `host_health_release` to tag `host-health-v0.1.0` and publish.
