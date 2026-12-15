# 12. Glossary

| Term | Meaning |
| --- | --- |
| Webhook delivery | One provider webhook request with its webhook delivery identifier. |
| Provider event envelope | An event record with provider metadata, receive time, and the payload. |
| Delivery key | Provider and webhook delivery identifier joined with a colon. The store uses it to recognize retries. |
| NATS subject | A routing name formed from `events`, the provider, and the event name. |
| Routing projection | A subset of routing fields that the encoder uses in place of a large payload. |
| Service liveness | Whether the HTTP service responds to a health probe. |
| Service readiness | Whether the listener is accepting traffic. |
