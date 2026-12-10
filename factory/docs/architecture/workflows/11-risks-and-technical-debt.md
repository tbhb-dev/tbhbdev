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
| The worker has only a sample workflow. | It proves the connection and nothing about factory work. | Add the first factory workflow and a decision record. |
| The package comment says the worker is for the event gateway, which no longer exists. | The comment misleads readers. | Reword the comment in a code change. |
| No deployment definition exists. | Nobody can tell how the worker runs outside tests. | See [Deployment view](07-deployment-view.md). |
| The plaintext default sends traffic unencrypted. | It is safe only on a trusted network, such as local development. | Decide whether production needs TLS to be required. |
| All components share one package. | The architecture check can't separate them. | Split packages when a second workflow arrives. |
