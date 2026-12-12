# 1. Introduction and goals

The events service gives provider deliveries a common envelope for downstream consumers. The gateway authenticates GitHub deliveries, stores them in JetStream, and archives them in Postgres. The binary also exposes service health.

| Stakeholder | Goal |
| --- | --- |
| Operators | Start the process, tell when its listener is ready, and drain requests during a restart. |
| Event producers | Submit authenticated deliveries and receive a response that reflects the outcome. |
| Event consumers | Route events by provider and event name using a shared envelope. |

The [context and scope](03-context-and-scope.md) identifies the live interfaces and the intake boundary.
