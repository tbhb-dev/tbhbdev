---
type: Readme
title: The claude-agent-acp adapter install role
description: Install a digest-pinned claude-agent-acp adapter beside any other version for the agent account.
tags: [ansible, agents, acp]
status: draft
---

`claude_agent_acp` installs `@agentclientprotocol/claude-agent-acp` for the agent account. `agent-accounts.yml`, `lab-hosts.yml`, `lab-macos.yml`, `pull-linux.yml`, and `pull-macos.yml` run it after `agent_account`. `meta/argument_specs.yml` lists the options.

## How the install works

The role refuses `root` and `tony`, reads the home directory of `claude_agent_acp_account` from the host account database, and skips hosts where the account doesn't exist yet. Under `become_user`, it checks that `npm` is on `claude_agent_acp_path`, downloads the pinned tarball from `claude_agent_acp_tarball_url`, verifies its `sha512` integrity digest against `claude_agent_acp_integrity`, and runs `npm install --omit=dev --ignore-scripts` into `~/.local/share/claude-agent-acp/<version>/`. After installation, `<binary> --version` must match `<version>`.

The role keeps older versions in place and points `~/.local/bin/claude-agent-acp` at the installed version when `claude_agent_acp_activate` is `true`. Pointing that symlink back at an older version directory rolls back without re-downloading.

## Verification scope

The `molecule/default/` scenario downloads the pinned package into an Ubuntu container, checks first-install preview, convergence, idempotence, `--version`, `--help` as `agent`, symlink ownership, older-version preservation, and digest-mismatch refusal. Run it with `mise run molecule -- claude_agent_acp`.
