---
type: Readme
title: The agent account role
description: Manage the agent account, its SSH launch keys, and its Bazel settings.
tags: [ansible, agents, ssh]
status: stable
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:c61d68f50aed260b
    at: "2026-11-23T11:13:59Z"
---

<!-- cspell:words chgrp socat -->

`agent_account` manages the `agent` account and the keys in `agent_account_keys`. Inventory adds the lab launch key on lab nodes and one exec launch key per controller on Linux and macOS agent hosts. Each launch line contains `ssh-ed25519`, the public key, and its comment. It excludes leading whitespace, `restrict`, `command=` or other options. Launch keys can open a shell or run commands as `agent`.

An empty `agent_exec_launch_keys` mapping doesn't add exec launch lines. Separate from the lab launch key, the existing controller key pairs remain available. The role maintains `authorized_keys` as an exclusive list.

The role also schedules `tbhbdev agent sweep` every `agent_account_sweep_interval_minutes` (default `15`) as a systemd user timer on Linux and a `launchd` daemon on macOS, logging to `~/.local/state/tbhbdev/agent-sweep.log` and removing any legacy `agent-run-cleanup` cron line.

## Linux account migration

On Linux, the account has user ID 24368 and its own primary group, `agent`, with group ID 24368. Group ownership of the home and deployment configuration uses that ID. An existing account with primary group ID 33835 migrates without moving its home or replacing its supplementary groups. The role limits changes to paths carrying the `devel` group ID inside the home and workspace, using `find -P` and `chgrp -h` without following symlinks. Set `agent_workspace_root` to override the workspace path. Otherwise the role resolves the configured workspace path relative to the home, using `Code` by default. File ownership by other groups stays the same. Removal of `devel` requires an empty group with no primary or supplementary members.

Before migration, task output records the old primary group and its ID, the previous `agent` group record, and the name, ID, remaining members, and matching paths for the legacy group. The removal task logs the group record again. Preserve the apply output for rollback. To restore host groups after reverting the PR, use the recorded primary group, recreate `devel`, and restore file groups with `chgrp -h`. In check mode the role previews the migration. An immediate second apply reports `changed=0`.

On macOS, the role preserves account behavior, preflight checks, and the existing `devel` primary group. Controller launch-key delivery outside the agent home keeps its existing operator ownership and group. Inside the agent home, the role migrates keys with the legacy group ID along with the other files.

## Bazel settings

`agent_account` replaces the agent's entire `~/.bazelrc` and creates `~/.cache/bazel-disk` with mode `0700` under the agent's home. Checkouts on the host share this cache. The Bazel server uses a 3 GiB heap and exits after 900 idle seconds. It also passes `GIT_CONFIG_GLOBAL` to repository rules with `common --repo_env=GIT_CONFIG_GLOBAL` so sandboxed runs can use a run-scoped git config.

The default share of CPU, memory, and jobs is a fixed `.25` of the host. Garbage collection drops entries unused for `7d` and keeps the cache under `50G`. Set `agent_account_bazel_disk_cache_max_size` to change the size. Lab Macs in the `lab_macos` inventory group use `20G`, and a host variable can override that size.

With `agent_account_bazel_remote_cache` on, the role appends the shared remote cache block to `~/.bazelrc` and installs the credential helper at `~/.config/bazel-cache/credential-helper` with mode `0700`. By default the role turns it on for any Linux or macOS host where `~/.config/bazel-cache/token` exists, which you place with mode `0600` before the run because the role doesn't write secrets. The block keeps uploads off with `--noremote_upload_local_results`, and `--config=ci` doesn't turn them on again.

`agent_account_bazel_remote_cache_url` has the address, and by default that's the Cloudflare Worker. Inventory sets another one to move a host to a cache inside the network. A lookup waits at most 10 seconds and isn't tried again. Bazel's circuit breaker stays off, because over HTTP it counts each missing entry as a failure and soon stops using a cache that works.

The block doesn't say which repository a build belongs to. Each repository sets that in its own `.bazelrc`, so that a build reads what the repository's CI stored.

```text
common --remote_header=Bazel-Cache-Repository=owner/repo
```

Without that line, a build reads only the entries that the repositories share.

Remote cache hosts also get `--remote_proxy=unix:<socket>` in that block, with the socket at `~/.config/bazel-cache/proxy.sock` (`agent_account_bazel_remote_proxy_socket`). A forwarder outside the sandbox serves it, because Bazel's cache client can't resolve the cache host inside `srt`: `socat` relays the socket to the cache's host and port, as a systemd user service on Linux and a launch daemon on macOS. macOS installs `socat` with Homebrew, as the account that owns `/opt/homebrew`, if the host lacks it. Set `agent_account_bazel_remote_proxy_socat` to where `socat` lives, or the role fails before it writes `~/.bazelrc`, which it does only after the forwarder runs. Linux sandbox policy needs `allowAllUnixSockets: true` for the socket. Because a content delivery network shares the cache's address with other sites, the socket limits the address and doesn't pin the host.

A repo hook calls the gate with `agent_account_bazel_gate_command`, `bazelisk run //:preflight`, and treats `agent_account_bazel_gate_busy_exit_code`, `75`, as busy.

Operators put the per-host `agent_account_bazel_memory_mb` and `agent_account_bazel_jobs` values in inventory.

Linux CI VM hosts override memory and jobs, because a resident virtual machine takes part of their memory. CPU keeps the `.25` default.

## Private repositories

The role installs a git credential helper at `~/.config/git/tbhb-dev-credential-helper` and a `~/.config/git/config` that sends `https://github.com/tbhb-dev/` URLs to it, so git in the agent account fetches private tbhb-dev repositories, such as a Bazel module that a repository pins, without a prompt. The helper returns the token from `~/.config/git/tbhb-dev-token`, a mode `0600` file that you place before the first run, because the role doesn't write the secret. The token must be read-only and scoped to the tbhb-dev organization. Without the token file the helper returns no credential and git fails as it did before. A run that sets `GIT_CONFIG_GLOBAL` skips this file.

## Tests

Molecule runs scenarios for a fresh account, migration of an existing account, a user ID clash, and a group ID clash. The existing-account scenario checks that check mode preserves the fixture, convergence migrates it, a repeat run leaves the account unchanged, outside paths and symlink targets keep their old groups, and a shared `devel` group survives. It also checks the rendered Bazel settings and the disk cache directory's ownership and mode.

## Known hazard

The role owns `the account’s tbhbdev configuration file` and removes lines added by hand on the next apply. Put any required line in `agent_account_tbhbdev_config` or its overrides. By default, the role renders all five references to credentials for the review and pull request apps on `unix_agent_hosts`. Use `agent_account_config_credentials_overrides` to replace an individual reference.
