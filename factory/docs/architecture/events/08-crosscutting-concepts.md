---
type: Architecture Overview
title: Cross-cutting concepts
description: Webhook trust, delivery identity, and event payload projection.
tags: [architecture, events]
status: stable
---

# 8. Cross-cutting concepts

## Authentication

The GitHub adapter disables its route when the signing secret is blank. It compares the HMAC-SHA256 of the unmodified request body with `X-Hub-Signature-256` before handing bytes to intake. [Webhook adapter](../../../events/internal/adapters/httpin/httpin.go)

## Identity and payload

An envelope records provider, event, delivery, repository when present, and receipt time in UTC. The subject uses `events.<provider>.<event>`. The store uses the provider and delivery ID as its deduplication key. A matching retry succeeds under the store contract, and a different body for the same key is a conflict. [Envelope](../../../events/envelope/envelope.go) · [Intake](../../../events/internal/domain/intake/github.go)

The encoder keeps the signed bytes for a full payload. Above 960 KiB, intake builds a projection with selected routing fields and `truncated: true`. The encoded payload then uses the projection, while the envelope still carries the original bytes for hashing. [Intake](../../../events/internal/domain/intake/github.go)
