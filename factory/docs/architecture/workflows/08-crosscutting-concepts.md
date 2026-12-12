---
type: Architecture Overview
title: Cross-cutting concepts
description: Logging, errors, and connection security in the workflows worker.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 8. Cross-cutting concepts

## Logging

The worker writes JSON logs with `log/slog` to standard error. It logs the start and stop, and any failure that ends the run. It doesn't print flag parsing errors, because they can quote argument values.

## Intake authorization

Before calling Temporal, the dispatcher checks each matching live route against the Cedar policy set. Cedar identifies the action by the stored event's provider and name.

| Cedar action | Attributes the decision reads | Events admitted |
| --- | --- | --- |
| `github.issue_comment` | Webhook `action` and `comment.author_association` | New comments from repository owners or organization members |
| `github.pull_request` | Event provider and name | Pull request activity |
| `derived.grafana_alert` | Event provider and name | Alerts from the dispatcher's derivation step |
| Other actions | Event provider and name | None |

GitHub supplies the comment author's association. When Cedar denies a route, the dispatcher drops it and logs the policy ID, route name, and event sequence. The dispatcher acknowledges the event after every matching route settles.

Workflows must check each action that depends on workflow state. A command workflow checks whether its current phase accepts the command.

## Errors

Each error wraps its cause with `%w` and says which step failed: reading the CA, loading the key pair, dialing, or starting the worker. The usage error is a sentinel, `errUsage`, so tests can match it.

## Connection security

Transport Layer Security (TLS) is opt-in. A CA file sets the root certificates. A certificate and key pair gives mutual TLS. A server name sets the name to verify. TLS 1.2 is the oldest version the worker accepts.

## Testing

The tests use a Temporal development server and generated certificates. They run the workflow end to end. Other tests cover the usage errors and the dial failure. A test for each TLS case checks the connection settings.
