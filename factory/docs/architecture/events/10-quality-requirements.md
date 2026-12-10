---
type: Architecture Overview
title: Quality requirements
description: Observable events service scenarios and the checks that exercise them.
tags: [architecture, events]
status: stable
---

# 10. Quality requirements

| Scenario | Expected result | Witness |
| --- | --- | --- |
| A caller runs `serve` and cancels its context. | The command answers health probes and exits cleanly after cancellation. | `//factory/events/internal/cli:cli_test` |
| GitHub sends a valid signed event or a valid `ping`. | The handler returns 202. Only the event reaches the supplied store. | `//factory/events/internal/adapters/httpin:httpin_test` |
| A caller sends a bad signature, exceeds the body limit, or reuses a delivery ID with a different body. | The handler rejects the request with 401, 413, or 409 respectively. The conflict status comes from the store result. | `//factory/events/internal/adapters/httpin:httpin_test` |
| A Go caller encodes a full event. | The encoder preserves the original payload bytes and derives the same subject and delivery key for the same inputs. | `//factory/events/envelope:envelope_test` |
| The architecture model changes. | The arc42 check finds all twelve sections. The render test exports context, container, and component diagrams from the extended workspace. | `:arc42_docs_test` and `:render_test` |
