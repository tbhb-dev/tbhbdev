# 11. Risks and technical debt

| Gap | Effect |
| --- | --- |
| An extended Postgres outage can outlast JetStream's retention window. | JetStream can expire events before the archive consumer stores them in Postgres. |
| Service readiness tracks NATS connectivity when the gateway accepts webhooks. | The process can be ready while the archive waits for Postgres. |
| Intake reads the body before it picks fields to keep. | The cap bounds one request at a time. More requests in flight use more memory. |
