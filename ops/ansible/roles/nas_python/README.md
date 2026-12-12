---
type: Readme
title: The Python role for the storage hosts
description: Install a uv-managed interpreter on the `Synology` storage hosts.
tags: [ansible, nas, python]
status: draft
---

<!-- cspell:words synology -->

`nas_python` installs the pinned `uv` release into the connecting user's `~/.local/bin` on a `Synology` storage host, then runs `uv python install`.

The Linux pull bootstrap also uses the role's `pull` tasks to install Ansible Core in a uv tool environment on that interpreter. On each run, the systemd unit invokes the resulting `ansible-pull` entry point from the same bin directory.

## The uv pin

`nas_python_uv_version` stays in the role's defaults and doesn't follow the `uv` pin in the repository's `mise.toml`. The role serves the runtime of the storage hosts, not a repository tool. Those hosts keep the `uv` and the interpreter they have until someone bumps this pin and its checksums on purpose. The run-host roles (`agent_workspace`, `ops_tbhbdev` and `tbhbops_tool`) run the repository tools, so they read the pin from `mise.toml`.
