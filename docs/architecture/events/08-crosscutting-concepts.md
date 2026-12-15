# 8. Cross-cutting concepts

## Authentication and payload handling

The adapter checks `X-Hub-Signature-256` using the configured secret and the original body. The envelope preserves those bytes for hashing. When intake produces a routing projection for a large body, encoding uses the selected routing fields and sets `truncated` in the projected payload.

## Identity and retries

The NATS subject has the form `events.<provider>.<event>`. The delivery key combines the provider and webhook delivery ID. The store contract treats a retry with the same body as success. A retry with a different body for the same key is a conflict.

## Process output

The shared command support handles output and diagnostics. The `version` command supplies text or JSON, and exit status lets callers check whether a probe succeeded.

[Envelope contract](../../../factory/events/envelope/envelope.go) · [Store contract](../../../factory/events/internal/domain/intake/github.go)
