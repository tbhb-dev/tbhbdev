---
type: Architecture Overview
title: Risks and technical debt
description: The known gaps of the workflows worker.
tags: [architecture, go, workflows]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-10T00:00:00Z"
---

# 11. Risks and technical debt

| Item | Effect | Next step |
| --- | --- | --- |
| The worker doesn't register a Temporal workflow. | It proves the connection and nothing about factory work. | Add the first factory Temporal workflow and a decision record. |
| The plaintext default sends traffic unencrypted. | It's safe on a trusted network, such as local development. | Decide whether production must require Transport Layer Security (TLS). |
| All components share one package. | The architecture check can't separate them. | Split the package when a second Temporal workflow arrives. |
