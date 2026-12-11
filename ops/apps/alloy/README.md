# Alloy on Docker hosts

One Grafana Alloy process on a Linux Docker host scrapes the PostgreSQL and
PgBouncer exporters and Temporal metrics. It discovers scrape addresses and
container logs through the local Docker socket. The exporters listen on the
Compose bridge network without publishing host ports.

Alloy sends telemetry over the OpenTelemetry Protocol (OTLP). Set these
environment variables for the Alloy process.

| Variable | Value |
| --- | --- |
| `ALLOY_MIMIR_OTLP_ENDPOINT` | OTLP/HTTP base URL for metrics, ending in `/otlp` for a direct Mimir connection |
| `ALLOY_LOKI_OTLP_ENDPOINT` | OTLP/HTTP base URL for logs, ending in `/otlp` for a direct Loki connection |
| `ALLOY_TEMPO_OTLP_ENDPOINT` | OTLP/HTTP base URL for traces |
| `ALLOY_ENVIRONMENT` | The host's telemetry environment, `production` by default |
| `ALLOY_OTLP_GRPC_ADDRESS` | gRPC listen address, `127.0.0.1:4317` by default |
| `ALLOY_OTLP_HTTP_ADDRESS` | HTTP listen address, `127.0.0.1:4318` by default |

Use a shared OTLP ingress URL if it routes each signal to its backend. Alloy
appends the signal path to each base URL.

On a Temporal host, set `ALLOY_OTLP_GRPC_ADDRESS` to the Docker host-gateway
address on port 4317 so the Temporal container can send traces over gRPC. The
Temporal service sends to it as `host.docker.internal`. Alloy needs
access to `/var/run/docker.sock` and write access to `/var/lib/alloy/data`
for its queues and log positions.

Check the configuration and start Alloy from the repository root.

```sh
alloy validate --stability.level=public-preview ops/apps/alloy/config.alloy
alloy run --stability.level=public-preview --storage.path=/var/lib/alloy/data ops/apps/alloy/config.alloy
```

Start the host collector before applying the Compose changes to keep telemetry
flowing. Remove the `alloy` keys from `postgres_limits` and `temporal_limits`
before applying either role. Compose removes the obsolete containers on the
next apply.
