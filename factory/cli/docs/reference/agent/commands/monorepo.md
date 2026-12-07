---
description: Mapping a public repository's files and importing them into the monorepo.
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
title: Monorepo commands
type: Reference
---

# Monorepo commands

`monorepo map CLONE COMMIT --dest FOLDER` writes the path map for importing a public repository into the monorepo. `monorepo import CLONE@COMMIT --map MAP --into CLONE` makes the import commit, and `monorepo verify CLONE@COMMIT --map MAP --tree CLONE` checks it. See [Monorepo import](../monorepo.md).
