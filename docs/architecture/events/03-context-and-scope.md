# 3. Context and scope

The `SystemContext` view shows the inherited Contributor and the GitHub ingress boundary. Operators can probe the running server. The GitHub path accepts signed deliveries when the operator supplies a NATS URL.

| Actor or caller | Interface | Status |
| --- | --- | --- |
| Operator | `tbhbdev-events serve`, `healthcheck`, and `version` | Available in the binary |
| Health probe | `GET /healthz` for service liveness and `GET /readyz` for service readiness | Available on the server |
| GitHub | Signed `POST /webhooks/github` | Available with NATS configured |
| Downstream consumers | JetStream and the public Go envelope package | The server publishes verified deliveries to JetStream. |

[Structurizr workspace](workspace.dsl) · [Command wiring](../../../factory/events/internal/cli/cli.go)
