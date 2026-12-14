---
type: Readme
title: The gitleaks install role
description: Install a hash-pinned gitleaks release for the agent account.
tags: [ansible, agents, gitleaks]
status: draft
---

`gitleaks_cli` installs the pinned gitleaks release for the agent account. `agent-accounts.yml`, `lab-hosts.yml`, `lab-macos.yml`, `pull-linux.yml`, and `pull-macos.yml` run it after `agent_account`, so every agent host that isn't Windows gets `gitleaks` without a manual step. `meta/argument_specs.yml` lists the options.

## What it installs

The pinned gitleaks `gitleaks_cli_version` goes to `gitleaks_cli_account`, which defaults to `agent`. A check refuses `root` and `tony`. Tasks run as the account through `become_user`, so no file under its home ends up root-owned. Reading the account's home from the host's account database, the role skips a host that lacks the account until the next run.

Unpacking puts the binary at `~/.local/share/tbhbdev/gitleaks/<version>/gitleaks`. A SHA-256 pin in `gitleaks_cli_sha256` guards the release archive download. `tar -xzf`, which the macOS and Linux tars both accept, unpacks it, and the binary gets mode `0755`. Once unpacked, `gitleaks version` must report the pinned version. Old versions stay in place, the symlink `~/.local/bin/gitleaks` points at the pinned one, and a final check validates resolution under the run account.

Check mode reports pending directories and the link without installing anything.

## Hash provenance

The role reads the pinned version from the repository's `mise.toml` and the archive hashes from `mise.lock`.
