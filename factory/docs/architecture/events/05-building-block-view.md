# 5. Building block view

The `Containers` view shows one Events server. The `Components` view follows the command and intake paths inside that Go binary's source tree.

| Component | Package | Responsibility |
| --- | --- | --- |
| Command line | `internal/cli`, `internal/cmd` | Bind flags and dispatch the command leaves. |
| Health endpoints | `internal/adapters/httpserver` | Serve probes, run the listener, and drain requests. |
| Readiness state | `internal/domain/health` | Report whether the listener accepts traffic. |
| GitHub webhook adapter | [HTTP intake](../../../events/internal/adapters/httpin) | Check the request path, cap the body, and map intake outcomes to HTTP responses. |
| GitHub intake | `internal/domain/intake` | Verify signatures and check metadata. Pass the envelope to the store. |
| Event envelope | `envelope` | Define encoding, the subject, the delivery key, and the body hash. |

The health endpoints form the live path. The GitHub adapter and its store callback can run in tests while service wiring is pending.

[Structurizr workspace](workspace.dsl) · [Events source](../../../events)
