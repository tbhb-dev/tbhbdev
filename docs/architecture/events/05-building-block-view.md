# 5. Building block view

The `Containers` view shows one Events server. The `Components` view follows the command and intake paths inside that Go binary's source tree.

| Component | Package | Responsibility |
| --- | --- | --- |
| Command line | `internal/cli`, `internal/cmd` | Bind flags and dispatch the command leaves. |
| Health endpoints | `internal/adapters/httpserver` | Serve probes, run the listener, and drain requests. |
| Service readiness state | `internal/domain/health` | Report whether the listener accepts traffic. |
| GitHub webhook adapter | [HTTP intake](../../../factory/events/internal/adapters/httpin) | Check the request path, cap the body, and map intake outcomes to HTTP responses. |
| GitHub intake | `internal/domain/intake` | Verify signatures and check metadata. Pass the envelope to the store. |
| Provider event envelope | `envelope` | Define encoding, the NATS subject, the delivery key, and the body hash. |
| JetStream store | [JetStream adapter](../../../factory/events/internal/adapters/jetstream) | Persist webhook delivery envelopes and deduplicate publishing retries. |
| Postgres archive | `internal/adapters/archive` | Copy deliveries from a durable JetStream consumer to the gateway database. |

[Structurizr workspace](workspace.dsl) · [Events source](../../../factory/events)
