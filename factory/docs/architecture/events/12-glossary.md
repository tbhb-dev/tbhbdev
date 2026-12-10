# 12. Glossary

| Term | Meaning |
| --- | --- |
| Delivery | One provider webhook request with its delivery identifier. |
| Event envelope | An event record with provider metadata, receive time, and the payload. |
| Delivery key | Provider and delivery identifier joined with a colon. The store uses it to recognize retries. |
| Subject | A routing name formed from `events`, the provider, and the event name. |
| Projection | A subset of routing fields that the encoder uses in place of a large payload. |
| Liveness | Whether the HTTP service responds to a health probe. |
| Readiness | Whether the listener is accepting traffic. |
