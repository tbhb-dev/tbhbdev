---
type: Readme
title: The sandbox-runtime install role
description: Install a digest-pinned sandbox-runtime for the agent account to run.
tags: [ansible, agents, sandbox]
status: draft
---

<!-- cspell:words socat -->

`sandbox_runtime` installs `srt`, the sandbox-runtime command, on a host. `playbooks/sandbox-runtime.yml` runs it on `agent_hosts:!windows`. Preview with `--check --diff`, then apply with `--limit` one node at a time. `meta/argument_specs.yml` lists the options.

## The install

`files/package.json` names the version, and `files/package-lock.json` holds the integrity digest of the package and of each dependency. Both go into `/opt/tbhbdev/sandbox-runtime/<version>-<digest>/` by the role, which runs `npm ci --omit=dev --ignore-scripts` there. The digest covers both files, so a lock-only refresh installs into a new directory and never into the active one. Any package whose digest differs from the lock makes `npm ci` stop with an integrity error, and the run fails. Everything installed belongs to the root user and lies outside every write root, so the agent account can run `srt` but can't change it.

Installs stay beside each other. `/opt/tbhbdev/sandbox-runtime/current` links to the active one, and `/usr/local/bin/srt` links through it. Rolling back means pointing `current` at an older directory. The role leaves old versions in place.

Before `current` moves, the staged `srt --help` runs as the agent account, so a broken install fails the run with the active one untouched. Last, `srt --help` runs again through the command link.

## Dependencies

On Linux the role fails before it installs anything when `/usr/bin/bwrap`, `/usr/bin/socat` or `/usr/bin/rg` is missing, or when `npm` isn't on the role's PATH. Install them first. On macOS `srt` checks no dependency, and the role checks for npm alone.

## Renovate

The npm manager of Renovate reads `files/package.json` and runs npm on the lock. One pull request bumps the version and every digest together. The rule in `renovate.json5` pins the version and groups the update.

## Left for follow-ups

The Agent Client Protocol adapters are outside this change. The host check that reports the active version, its digest, the dependency versions, the adapters, and the Claude Code version is outside it too.

## Verification scope

`molecule/default/` installs the real pinned package into an Ubuntu container and runs `srt --help` as the agent account. It then proves the role refuses a lock with a changed digest and a host without `socat`. Run it with `mise run molecule -- sandbox_runtime` from the checkout root. It runs on Linux and skips macOS.
