# Host Alloy

One Grafana Alloy process on a Linux Docker host scrapes the PostgreSQL and
PgBouncer exporters and Temporal metrics. It discovers scrape addresses and
container logs through the local Docker socket. The exporters keep their
Compose bridge addresses and publish no ports on the host.

Set these variables for the Alloy process:

| Variable | Value |
| --- | --- |
| `ALLOY_MIMIR_OTLP_ENDPOINT` | OTLP/HTTP base URL for metrics, ending in `/otlp` for a direct Mimir connection |
| `ALLOY_LOKI_OTLP_ENDPOINT` | OTLP/HTTP base URL for logs, ending in `/otlp` for a direct Loki connection |
| `ALLOY_TEMPO_OTLP_ENDPOINT` | OTLP/HTTP base URL for traces |
| `ALLOY_ENVIRONMENT` | The host's telemetry environment, `production` by default |
| `ALLOY_OTLP_HTTP_ADDRESS` | HTTP listen address, `127.0.0.1:4318` by default |

The three outputs can also use the same OTLP ingress URL when that endpoint
routes each signal to its backend. Alloy appends the signal path to each base
URL. The gRPC receiver listens on `127.0.0.1:4317`.

On a Temporal host, set `ALLOY_OTLP_HTTP_ADDRESS` to the Docker host-gateway
address on port 4318 so the Temporal container can send traces. Alloy needs
access to `/var/run/docker.sock` and write access to `/var/lib/alloy/data`
for its queues and log positions.

From the repository root, validate the configuration and run it:

```sh
alloy validate --stability.level=public-preview ops/apps/alloy/config.alloy
alloy run --stability.level=public-preview --storage.path=/var/lib/alloy/data ops/apps/alloy/config.alloy
```

Start the host collector before applying the Compose changes to keep telemetry
flowing. Remove the `alloy` keys from `postgres_limits` and `temporal_limits`
before applying either role. Compose removes the obsolete containers on the
next apply.
