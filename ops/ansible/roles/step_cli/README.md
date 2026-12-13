---
type: Readme
title: The step install role
description: Install a hash-pinned `step` release for the ops account.
tags: [ansible, ops, step]
status: draft
---

`step_cli` installs the pinned `step` command for the `ops` account. `ops-tbhbdev.yml` runs it on `operator_macs`, where the play connects as `ops` and `ops` doesn't have sudo. `playbooks/dqt-temporal-certificates.yml` and `apps/temporal/issue-certificates.py` run `step` from the controller's PATH, and Homebrew isn't an option because `ops` can't write to `/opt/homebrew`. `meta/argument_specs.yml` lists the options.

## What it installs

`step` at `step_cli_version` goes to `step_cli_account`, which defaults to `ops`. A check refuses `root` and `tony`, and a missing account fails the run because `ops` exists before this role runs.

The tasks run as that account. When the play already connects as it, which is how `ops-tbhbdev.yml` runs, the tasks skip `become`. Otherwise they become the account, so no file under its home ends up root-owned.

Unpacking puts the binary at `~/.local/share/tbhbdev/step/<version>/step`. A sha256 pin in `step_cli_sha256` guards the download of `step_<platform>.tar.gz` from the `smallstep/cli` release. `tar -xzf --strip-components=2`, which the macOS and Linux tars both accept, extracts `step_<platform>/bin/step` alone, and the binary gets mode `0755`. Once unpacked, `step version` must report `Smallstep CLI/<version>`. Old versions stay in place, and the symlink `~/.local/bin/step` points at the pinned one.

Check mode reports pending directories and the link without installing anything.

## The PATH

The role links `step` into `~/.local/bin`, and a non-interactive `ops` ssh session doesn't have that directory on its PATH, the same as for `tbhbdev` (see the [ops tools role](../ops_tbhbdev/README.md)). Run the certificate play with `~/.local/bin` on the PATH, as in `PATH="$HOME/.local/bin:$PATH" mise run playbook -- playbooks/dqt-temporal-certificates.yml`. `ops_apply_account` writes `ops_apply_account_path` into `~/.ssh/environment`, but it targets the Linux `lab` hosts and sets `/home/ops`, so it doesn't reach a macOS controller.

## Hash provenance

The role reads the pinned version from the repository's `mise.toml` and the archive hashes from `mise.lock`. Both name the unversioned `step_<platform>.tar.gz` assets. `mise lock step` filled the lock, and it records `provenance = "cosign"` for each platform. The role itself checks only the sha256 and doesn't verify the signature.

## Verification scope

The `molecule/default/` scenario downloads the real pinned release into an Ubuntu container and creates `ops` there. It connects as root and becomes `ops`. It checks a first-install preview, convergence, unchanged state on repeat runs, the command's version and mode, and that nothing under the `ops` home is root-owned. Run it with `mise run molecule -- step_cli` from the checkout root. The scenario runs on Linux, so no test covers the unpack with the macOS tar or the path that skips `become` when the play connects as `ops`.
