---
type: Architecture Overview
title: Glossary
description: Terms for event routing, webhook intake, and process lifecycle.
tags: [architecture, events]
status: stable
---

# 12. Glossary

| Term | Meaning |
| --- | --- |
| Delivery ID | The provider's identifier for a webhook delivery. For GitHub this comes from `X-GitHub-Delivery`. |
| Delivery key | The provider and delivery ID joined with a colon for retry deduplication. |
| Envelope | The shared representation of one event and its provider payload. |
| Subject | The routing name derived from the provider and event name. |
| Projection | A reduced payload that keeps routing fields and sets `truncated: true`. |
| Liveness | Whether the process answers `GET /healthz`. |
| Readiness | Whether the service reports that it accepts traffic through `GET /readyz`. |
| Drain | The shutdown phase that stops new connections and waits for active requests to finish. |
