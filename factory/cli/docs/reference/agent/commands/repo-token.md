---
description: The library that requests a repository-restricted token for the ops deployer.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:5791e98cf8338ef1
    at: "2026-12-07T13:33:40Z"
status: stable
tags: [agent]
title: Repository token library
type: Reference
---

# Repository token library

`tbhbdev.repo.token` is a library for the ops deployer.
It uses explicit Connect credentials to request a token restricted to one repository and run Git with that token in memory.
