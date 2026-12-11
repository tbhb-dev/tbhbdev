---
type: Readme
title: The sandbox-runtime install role
description: Install a digest-pinned sandbox-runtime for the agent account to run.
tags: [ansible, agents, sandbox]
status: draft
---

`sandbox_runtime` installs `srt`, the sandbox-runtime command, once per host. `playbooks/sandbox-runtime.yml` runs it on `agent_hosts:!windows`. Preview with `--check --diff`, then apply with `--limit` one node at a time. `meta/argument_specs.yml` lists the options.

## The install

`files/package.json` names the version and `files/package-lock.json` holds the integrity digest of the package and each of its dependencies. The role copies both into `/opt/tbhbdev/sandbox-runtime/<version>/` and runs `npm ci --omit=dev --ignore-scripts` there. `npm ci` stops with `EINTEGRITY` when a tarball's digest differs from the lock, so a changed digest fails the run. The install is owned by root and sits outside every write root, so the agent account can run `srt` and never change it.

Versions sit beside each other. The link `/opt/tbhbdev/sandbox-runtime/current` points at the active one and `/usr/local/bin/srt` links through it. To roll back, point `current` at an older directory. The role never deletes a version.

The role ends by running `srt --help` as the agent account.

## Dependencies

On Linux the role fails before it installs anything when `/usr/bin/bwrap`, `/usr/bin/socat` or `/usr/bin/rg` is missing, or when `npm` is not on the role's PATH. Install them first. On macOS `srt` checks no dependency, and the role checks only for npm.

## Renovate

Renovate's npm manager reads `files/package.json` and runs npm on the lock, so one pull request bumps the version and every digest together. The rule in `renovate.json5` pins the version exactly and groups the update.

## Left for follow-ups

The Agent Client Protocol adapters, and the host check that reports the active version, its digest, the dependency versions, the adapters and the Claude Code version, are not part of this change.

## Verification scope

`molecule/default/` installs the real pinned package into an Ubuntu container, runs `srt --help` as the agent account, then proves the role refuses a lock with a changed digest and a host without `socat`. Run it with `mise run molecule -- sandbox_runtime` from the checkout root. It runs on Linux only.
