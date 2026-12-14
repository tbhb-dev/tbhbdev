---
type: Readme
title: The codex-acp adapter install role
description: Install a digest-pinned codex-acp adapter beside any other version for the agent account.
tags: [ansible, agents, acp]
status: draft
---

`codex_acp` installs `@agentclientprotocol/codex-acp` for the agent account. `agent-accounts.yml`, `lab-hosts.yml`, `lab-macos.yml`, `pull-linux.yml`, and `pull-macos.yml` run it after `agent_account`. `meta/argument_specs.yml` lists the options.

## How the install works

The role refuses `root` and `tony`, reads the home directory of `codex_acp_account` from the host account database, and skips hosts where the account doesn't exist yet. Under `become_user`, it checks that `npm` is on `codex_acp_path`, downloads the pinned tarball from `codex_acp_tarball_url`, verifies its `sha512` integrity digest against `codex_acp_integrity`, and runs `npm install --omit=dev --ignore-scripts` into `~/.local/share/codex-acp/<version>/`. After installation, `<binary> --version` must match `@agentclientprotocol/codex-acp <version>`.

The role keeps older versions in place and points `~/.local/bin/codex-acp` at the installed version when `codex_acp_activate` is `true`. Pointing that symlink back at an older version directory rolls back without re-downloading.

## Verification scope

The `molecule/default/` scenario downloads the pinned package into an Ubuntu container, checks first-install preview, convergence, idempotence, `--version`, `cli --help` as `agent`, symlink ownership, older-version preservation, and digest-mismatch refusal. Run it with `mise run molecule -- codex_acp`.
