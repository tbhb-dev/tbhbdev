# 1. Introduction and goals

The events service gives provider deliveries a common envelope for downstream consumers. Signed GitHub deliveries go to JetStream after authentication. A durable consumer archives them in Postgres. Operators can probe service health on the same listener.

| Stakeholder | Goal |
| --- | --- |
| Operators | Start the process, tell when its listener is ready, and drain requests during a restart. |
| Event producers | Submit authenticated deliveries and receive a response that reflects the outcome. |
| Event consumers | Route events by provider and event name using a shared envelope. |

The [context and scope](03-context-and-scope.md) identifies the live interfaces and the intake boundary.
