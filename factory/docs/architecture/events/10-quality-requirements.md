---
type: Architecture Overview
title: Quality requirements
description: Observable events service scenarios and the checks that exercise them.
tags: [architecture, events]
status: stable
---

# 10. Quality requirements

<!-- cspell:words httpin -->

| Scenario | Expected result | Witness |
| --- | --- | --- |
| A caller runs `serve` and cancels its context. | Health probes return 200 while `serve` runs. After cancellation, the command exits cleanly. | `//factory/events/internal/cli:cli_test` |
| GitHub sends a valid signed event or a valid `ping`. | Both deliveries receive 202. Intake sends the event to the store and handles `ping` itself. | `//factory/events/internal/adapters/httpin:httpin_test` |
| A delivery has a bad signature or exceeds the body limit. A store may also report that the delivery key already has a different body. | The handler returns 401 for a bad signature and 413 for a body over the limit. It maps the store conflict to 409. | `//factory/events/internal/adapters/httpin:httpin_test` |
| A Go caller encodes a full event. | The encoder preserves the original payload bytes and derives the same subject and delivery key for the same inputs. | `//factory/events/envelope:envelope_test` |
| The architecture model changes. | Bazel checks for all twelve arc42 sections. Structurizr renders the context, container, and component views from the extended workspace. | `:arc42_docs_test` and `:render_test` |
