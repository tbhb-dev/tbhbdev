# 9. Architecture decisions

| Decision | Rationale | Evidence |
| --- | --- | --- |
| Keep service health independent of event infrastructure. | Operators can start, probe, and drain the process before connecting a store or broker. | [Decision record](decisions/0001-keep-service-health-independent.md) |
| Use a store callback at the intake boundary. | The caller supplies persistence. The HTTP layer maps the outcome to a webhook delivery response. | [Intake](../../../factory/events/internal/domain/intake/github.go) |
| Share envelope rules as a public Go package. | Producers and consumers can use the same NATS subject and delivery key without importing service internals. | [Envelope](../../../factory/events/envelope/envelope.go) |
