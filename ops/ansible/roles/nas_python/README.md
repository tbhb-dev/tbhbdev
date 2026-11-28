---
type: Readme
title: The NAS Python role
description: Install a uv-managed CPython on a Synology NAS.
tags: [ansible, nas, python]
status: draft
---

`nas_python` installs the pinned `uv` release into the connecting user's `~/.local/bin` on a Synology NAS, then runs `uv python install`.

## The uv pin

`nas_python_uv_version` stays in the role's defaults and doesn't follow the `uv` pin in the repository's `mise.toml`. The role serves the NAS runtime, not a repository tool: the NAS keeps the `uv` and the interpreter it has until someone bumps this pin and its checksums on purpose. The run-host roles (`agent_workspace`, `ops_tbhbdev` and `tbhbops_tool`) run the repository tools, so they read the pin from `mise.toml`.
