# 11. Risks and technical debt

| Gap | Effect |
| --- | --- |
| The archive can fall behind JetStream retention during a prolonged Postgres outage. | The gateway can continue accepting events, and expired messages are no longer available to archive. |
| Readiness tracks NATS connectivity when intake is enabled. | The process can be ready while the archive waits for Postgres. |
| Intake reads the body before it picks fields to keep. | The cap bounds one request at a time. More requests in flight use more memory. |
