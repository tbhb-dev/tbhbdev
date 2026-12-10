# 3. Context and scope

The `SystemContext` view shows the inherited Contributor and the GitHub ingress boundary. Operators can probe the running server today. The GitHub path shows how the adapter handles requests once a listener calls it.

| Actor or caller | Interface | Status |
| --- | --- | --- |
| Operator | `tbhbdev-events serve`, `healthcheck`, and `version` | Available in the binary |
| Health probe | `GET /healthz` for liveness and `GET /readyz` for readiness | Available on the server |
| GitHub | Signed `POST /webhooks/github` | Implemented in the adapter |
| Downstream consumers | The public Go envelope package | Available to import. Event delivery is outside the running server. |

[Structurizr workspace](workspace.dsl) · [Command wiring](../../../events/internal/cli/cli.go)
