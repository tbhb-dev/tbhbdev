---
type: Readme
title: The codex-acp adapter install role
description: Install a digest-pinned codex-acp adapter beside any other version for the agent account.
tags: [ansible, agents, acp]
status: draft
---

<!-- cspell:words agentclientprotocol -->

`codex_acp` installs `@agentclientprotocol/codex-acp` for the agent account. `agent-accounts.yml`, `lab-hosts.yml`, `lab-macos.yml`, `pull-linux.yml`, and `pull-macos.yml` run it after `agent_account`. `meta/argument_specs.yml` lists the options.

## The install

This role refuses `root` and `tony`. It reads the home directory of `codex_acp_account` from the host account database and skips hosts where the account doesn't exist yet.

When `npm` is missing from `codex_acp_path`, the role installs `nodejs` and `npm` with `apt` on Debian/Ubuntu or `node` with Homebrew on macOS before running the account tasks. Account tasks run with `become_user`. Ansible downloads the pinned tarball from `codex_acp_tarball_url` against the `sha512` digest in `codex_acp_integrity`, then runs `npm install --omit=dev --ignore-scripts` into `~/.local/share/codex-acp/<version>/`. Verification requires `<binary> --version` to match `@agentclientprotocol/codex-acp <version>`.

Older versions stay in place. When `codex_acp_activate` is `true`, `~/.local/bin/codex-acp` links to the installed version. Pointing that symlink back at an older version's `node_modules/.bin/codex-acp` executable rolls back without re-downloading.

## Verification scope

`molecule/default/` downloads the pinned package into an Ubuntu container and runs `--version` and `cli --help` as `agent`. It also checks preview mode, idempotence, symlink ownership, older-version preservation, and digest-mismatch refusal. Run it with `mise run molecule -- codex_acp`.
