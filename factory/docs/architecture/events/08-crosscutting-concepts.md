---
type: Architecture Overview
title: Cross-cutting concepts
description: Webhook trust, delivery identity, and event payload projection.
tags: [architecture, events]
status: stable
---

# 8. Cross-cutting concepts

## Authentication

GitHub authenticates the request body with `HMAC-SHA256`. The adapter verifies `X-Hub-Signature-256` against the original body before it calls intake. A blank signing secret disables the route. [Webhook adapter](../../../events/internal/adapters/httpin/httpin.go)

## Identity and payload

Each envelope identifies its provider, event, and delivery. Intake adds the time of receipt in Coordinated Universal Time and the repository name when present. Subjects take the form `events.<provider>.<event>`. A store uses the provider and delivery ID as its deduplication key. Matching retries succeed under the store contract. Reusing the key with a different body is a conflict. [Envelope](../../../events/envelope/envelope.go) · [Intake](../../../events/internal/domain/intake/github.go)

For full payloads, encoding preserves the signed bytes. When a body exceeds 960 KiB, intake selects routing fields for a projection and adds `truncated: true`. Encoding uses that projection, and the envelope retains the original bytes for hashing. [Intake](../../../events/internal/domain/intake/github.go)
