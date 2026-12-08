---
type: Standard
id: configuration
practice: software-development
title: Configuration standard
description: Configuration layers, their permissions, and how the tool reports where a setting came from.
status: active
owner: tools
updated: "2026-12-08"
---

# Configuration standard

## Purpose

Use this standard to explain which input supplied each setting of the command-line tool across hosts and worktrees.
It states the eight configuration layers, the permissions on each layer, and how the tool reports a value's origin.

## Scope

This standard covers macOS and Linux. `factory/config/load` alone reads the environment, flags, and files for the configuration model. Other config packages operate on supplied values.
Rule IDs use the prefix `configuration`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `configuration-001` | `must` | Resolve a setting from the eight layers in this order, where each later layer overrides the earlier ones: defaults, system, user, committed repository, repository-local, worktree, environment, flags. | One order lets a reader predict the result. | Pull request review and golden file `precedence` for each adjacent pair |
| `configuration-002` | `must` | Take layer 1 values from the schema embedded in the binary. | A default doesn't depend on the host. | Pull request review and golden file `defaults` |
| `configuration-003` | `must` | Read layer 2 from `SYS/tbhbdev/config.toml`, where `SYS` is the first absolute entry in colon-separated `XDG_CONFIG_DIRS`, or `/etc/xdg` when none is absolute. | Hosts with and without an override find the same file. | Pull request review and golden file `system` |
| `configuration-004` | `must` | Read layer 3 from `$XDG_CONFIG_HOME/tbhbdev/config.toml`, or `$HOME/.config/tbhbdev/config.toml` when `XDG_CONFIG_HOME` is unset, empty, or relative. | Both operating systems resolve the user file the same way. | Pull request review and golden file `user` |
| `configuration-005` | `must` | Read layer 4 from `ROOT/.tbhbdev/config.toml` and accept the keys on the repository-safe allowlist and no others, which starts with `cli.github_timeout`. | A committed file can't change a setting that nobody reviewed as repository-safe. | Pull request review and golden file `committed` |
| `configuration-006` | `must` | Read layer 5 from `COMMON/tbhbdev/config.toml` so that every worktree of one repository sees it. | One file sets a value for all linked checkouts. | Pull request review and golden file `repository-local` |
| `configuration-007` | `must` | Read layer 6 from `GITDIR/tbhbdev/config.worktree.toml` so that it applies to one worktree. | Each worktree has its own values. | Pull request review and golden file `worktree` |
| `configuration-008` | `must` | Read layer 7 through the binding registered for each environment name and no other, and tell unset, empty, zero, and malformed values apart. | An unregistered or empty variable can't override a setting. | Pull request review and golden file `environment` |
| `configuration-009` | `must` | Read layer 8 from the registered flags that the invocation changed and from no others. | A parser default can't hide a lower layer. | Pull request review and golden file `flags` |
| `configuration-010` | `must` | Pass `load` the worktree root (`ROOT`), absolute Git directory (`GITDIR`), and common directory (`COMMON`), or none, from one walk to the nearest `.git` entry. | Every command and hook finds the same layers 4 to 6. | Pull request review and golden file `discovery` |
| `configuration-011` | `must` | Skip layers 4 to 6 outside Git or inside a Git directory, and fail on unreadable or invalid Git metadata. | A command reads each repository file from its own place and reports a broken checkout. | Pull request review and golden file `discovery` |
| `configuration-012` | `must` | Ignore `GIT_DIR`, `GIT_WORK_TREE`, and `GIT_COMMON_DIR` during discovery. | An inherited Git override can't move the repository layers. | Pull request review and golden file `discovery` |
| `configuration-013` | `must` | When `TBHBDEV_CONFIG` is nonempty, read that one required file in place of layers 2 to 6 and fail when the file is missing, unreadable, or invalid. | An isolated run reads the file it names. | Pull request review and golden file `replacement` |
| `configuration-014` | `must` | When `--no-user-config` or `TBHBDEV_NO_USER_CONFIG` is true, skip layers 2 and 3, and let an explicitly changed flag override the variable. | Agent and CI runs get an isolated host configuration. | Pull request review and golden file `skip-user` |
| `configuration-015` | `must` | Reject in layer 4 any secret and any reference to one, including a credential path or nested entry, before merging. | A committed file doesn't store a credential or a pointer to one. | Pull request review and golden file `committed-secret` |
| `configuration-016` | `must` | Give a raw secret no file binding, so that layers 2, 3, 5, and 6 hold credential references and credential paths. | A raw secret stays out of every file on disk. | Pull request review and golden file `file-binding` |
| `configuration-017` | `must` | Treat a replacement file, or its resolved target, inside a checkout as tracked for permissions, even when Git doesn't track it. | A symlink or untracked file can't bypass the committed-layer limits. | Pull request review and golden file `replacement` |
| `configuration-018` | `must` | Reject a symlink redirect in the committed configuration path. | The committed file is the file in the checkout. | Pull request review and golden file `committed` |
| `configuration-019` | `must` | Reject a file that selects another layer. Reject a file that changes its own permissions or supplies process context. | A file can't widen its own authority. | Pull request review and golden file `file-authority` |
| `configuration-020` | `must` | Reject an unknown or forbidden key in every layer, including a key that a later layer shadows. | A bad key stays an error when a later layer overrides it. | Pull request review and golden file `rejection` |
| `configuration-021` | `must` | Merge maps recursively by literal key and replace lists, including with an empty list, and scalars. | The result of a merge follows from the types alone. | Pull request review and golden file `merge` |
| `configuration-022` | `must` | Record the layer and the normalized source for each winning leaf value. | A reader can find the input that supplied any setting. | Pull request review and golden file `origin` |
| `configuration-023` | `must` | Make `config show` report each requested key's value and origin and mask every secret. | Inspection explains a value without exposing a secret. | Pull request review and golden file `show` |
| `configuration-024` | `must` | Make `config check` check offline and report the source, key, and fix for each failure. | A user can correct a file without a service call. | Pull request review and golden file `check` |
| `configuration-025` | `must` | Load the configuration once per work command, and never for help or version. | A command works from one immutable snapshot. | Pull request review and golden file `load-once` |

### Environment names

Each name has one owner. The owner reads the name and no other package does.

| Name | Key or disposition | Owner |
| --- | --- | --- |
| `GIT_COMMON_DIR` | Ignored by discovery | `factory/config/load` |
| `GIT_DIR` | Ignored by discovery | `factory/config/load` |
| `GIT_WORK_TREE` | Ignored by discovery | `factory/config/load` |
| `HOME` | `paths.home` | `factory/config/load` |
| `TBHBDEV_CONFIG` | `load.file` | `factory/config/load` |
| `TBHBDEV_NO_USER_CONFIG` | `load.no_user_config` | `factory/config/load` |
| `XDG_CONFIG_DIRS` | `paths.system_config_dirs` | `factory/config/load` |
| `XDG_CONFIG_HOME` | `paths.config_home` | `factory/config/load` |

**Retired IDs (never reused):** none.

## How it's checked

Reviewers check each rule against this page. Issues 8 to 10 add the golden files named in `enforced_by`. Before then, the reviewer compares the change with the rule and records the evidence in the pull request.

Each golden file runs in a hermetic home with its own environment and scratch worktrees. It gives every layer a distinct value for one repository-safe key, then saves the value, the layer, and the normalized source. Removing the higher layer of an adjacent pair must bring back the lower layer's origin.

Check the environment table against the environment reference. Each name has one row and one owner.

## Exceptions

Help and version skip configuration file discovery. Protocol adapters consume the runtime inputs that the registry assigns to them.

## Related

- [Standard for writing standards](standards.md)
- [Repository instructions](../../AGENTS.md)
