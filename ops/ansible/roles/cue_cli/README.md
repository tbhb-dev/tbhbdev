---
type: Readme
title: The cue install role
description: Install a hash-pinned cue release for the agent account.
tags: [ansible, agents, cue]
status: draft
---

`cue_cli` installs the pinned cue release for the agent account. `agent-accounts.yml`, `lab-hosts.yml` and `lab-macos.yml` run it after `agent_account`, so every agent host that is not Windows gets cue without a hand step. `meta/argument_specs.yml` lists the options.

## The cue install

cue `cue_cli_version` goes to `cue_cli_account`, which defaults to `agent`. A check refuses `root` and `tony`. Tasks run as the account through `become_user`, so no file under its home ends up root-owned. Reading the account's home from the host's account database, the role skips a host that lacks the account until the next run.

The version unpacks into `~/.local/share/cue/<version>/cue`. The role downloads the release archive against its sha256 pin in `cue_cli_sha256`, then runs `tar -xzf`, which the macOS and Linux tars both accept, and sets the binary mode to `0755`. After it unpacks the archive, `cue version` must report the version. The symlink `~/.local/bin/cue` points at the pinned version. The role never deletes an old version.

Check mode reports pending directories and the link without installing anything.

## Hash provenance

`defaults/main.yml` defines the version and hashes. They match the cue entries in the repository's `mise.toml` and `mise.lock`, so update them together.

## Verification scope

The `molecule/default/` scenario downloads the real pinned release into an Ubuntu container. It checks a first-install preview, convergence, unchanged state on repeat runs, the command's version and mode, and that nothing under the agent home is root-owned. Run it with `mise run molecule -- cue_cli` from the checkout root. The scenario runs on Linux and skips macOS, so no test covers the unpack with the macOS tar.
