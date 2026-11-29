---
type: Readme
title: The CUE install role
description: Install a hash-pinned CUE release for the agent account.
tags: [ansible, agents, cue]
status: draft
---

`cue_cli` installs the pinned CUE release for the agent account. `agent-accounts.yml`, `lab-hosts.yml` and `lab-macos.yml` run it after `agent_account`, so every agent host that isn't Windows gets `cue` without a hand step. `meta/argument_specs.yml` lists the options.

## What it installs

CUE `cue_cli_version` goes to `cue_cli_account`, which defaults to `agent`. A check refuses `root` and `tony`. Tasks run as the account through `become_user`, so no file under its home ends up root-owned. Reading the account's home from the host's account database, the role skips a host that lacks the account until the next run.

Unpacking puts the binary at `~/.local/share/tbhbdev/cue/<version>/cue`. The role assumes `XDG_DATA_HOME` is unset for the agent account so the review validator looks in this directory. A sha256 pin in `cue_cli_sha256` guards the release archive download. `tar -xzf`, which the macOS and Linux tars both accept, unpacks it, and the binary gets mode `0755`. Once unpacked, `cue version` must report the pinned version. Old versions stay in place, and the symlink `~/.local/bin/cue` points at the pinned one.

Check mode reports pending directories and the link without installing anything.

## Hash provenance

`defaults/main.yml` defines the version and hashes. They match the CUE entries in the repository's `mise.toml` and `mise.lock`, so update them together.

## Verification scope

The `molecule/default/` scenario downloads the real pinned release into an Ubuntu container. It checks a first-install preview, convergence, unchanged state on repeat runs, the command's version and mode, and that nothing under the agent home is root-owned. Run it with `mise run molecule -- cue_cli` from the checkout root. The scenario runs on Linux and skips macOS, so no test covers the unpack with the macOS tar.
