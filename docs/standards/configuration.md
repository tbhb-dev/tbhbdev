# Configuration standard

## Purpose

Use this standard to explain which input supplied each setting of the command-line tool across hosts and worktrees.
It states the eight configuration layers, the permissions on each layer, and how the tool reports a value's origin.

## Scope

This standard covers macOS and Linux. Only `factory/config/load` reads the environment, flags, and files for the configuration model. Other config packages operate on supplied values.
Rule IDs use the prefix `configuration`.

## Rules

| ID | Level | Rule | Reason | `enforced_by` |
| --- | --- | --- | --- | --- |
| `configuration-001` | `must` | Resolve a setting from the eight layers in this order, where each later layer overrides the earlier ones: defaults, system, user, committed repository, repository-local, worktree, environment, flags. | One order lets a reader predict which input wins. | Pull request review; golden file `precedence` for each adjacent pair |
| `configuration-002` | `must` | Take layer 1 values only from the schema embedded in the binary. | A default cannot depend on the host. | Pull request review; golden file `defaults` |
| `configuration-003` | `must` | Read layer 2 from `SYS/tbhbdev/config.toml`, where `SYS` is the first absolute entry in colon-separated `XDG_CONFIG_DIRS`, or `/etc/xdg` when none is absolute. | Hosts with and without an override find the same file. | Pull request review; golden file `system` |
| `configuration-004` | `must` | Read layer 3 from `$XDG_CONFIG_HOME/tbhbdev/config.toml`, or `$HOME/.config/tbhbdev/config.toml` when `XDG_CONFIG_HOME` is unset, empty, or relative. | Both operating systems resolve the user file the same way. | Pull request review; golden file `user` |
| `configuration-005` | `must` | Read layer 4 from `ROOT/.tbhbdev/config.toml` and accept only keys on the repository-safe allowlist, which starts with `cli.github_timeout`. | A committed file cannot change a setting that a contributor did not review as repository-safe. | Pull request review; golden file `committed` |
| `configuration-006` | `must` | Read layer 5 from `COMMON/tbhbdev/config.toml` so that every worktree of one repository sees it. | One file sets a value for all linked checkouts. | Pull request review; golden file `repository-local` |
| `configuration-007` | `must` | Read layer 6 from `GITDIR/tbhbdev/config.worktree.toml` so that it applies to one worktree. | Two worktrees can hold different values at once. | Pull request review; golden file `worktree` |
| `configuration-008` | `must` | Read layer 7 only through the binding registered for each environment name, and tell unset, empty, zero, and malformed values apart. | An unregistered or empty variable cannot silently override a setting. | Pull request review; golden file `environment` |
| `configuration-009` | `must` | Read layer 8 only from registered flags that the invocation explicitly changed. | A parser default cannot hide a lower layer. | Pull request review; golden file `flags` |
| `configuration-010` | `must` | Pass `load` the worktree root (`ROOT`), absolute Git directory (`GITDIR`), and common directory (`COMMON`), or none, from one walk to the nearest `.git` entry. | Every command and hook finds the same layers 4 to 6. | Pull request review; golden file `discovery` |
| `configuration-011` | `must` | Skip layers 4 to 6 outside Git or inside a Git directory, and fail on unreadable or invalid Git metadata. | A command never reads a repository file from the wrong place or hides a broken checkout. | Pull request review; golden file `discovery` |
| `configuration-012` | `must` | Ignore `GIT_DIR`, `GIT_WORK_TREE`, and `GIT_COMMON_DIR` during discovery. | An inherited Git override cannot move the repository layers. | Pull request review; golden file `discovery` |
| `configuration-013` | `must` | When `TBHBDEV_CONFIG` is nonempty, read that one required file in place of layers 2 to 6 and fail if it is missing, unreadable, or invalid. | An isolated run reads exactly the file it names. | Pull request review; golden file `replacement` |
| `configuration-014` | `must` | When `--no-user-config` or `TBHBDEV_NO_USER_CONFIG` is true, skip layers 2 and 3, with an explicitly changed flag winning over the variable. | Agent and CI runs get an isolated host configuration. | Pull request review; golden file `skip-user` |
| `configuration-015` | `must` | Reject in layer 4 any secret and any reference to one, including a credential path or nested entry, before merging. | A committed file cannot carry or point to a credential. | Pull request review; golden file `committed-secret` |
| `configuration-016` | `must` | Give a raw secret no file binding, so that layers 2, 3, 5, and 6 hold only credential references and credential paths. | A file on disk never holds a raw secret. | Pull request review; golden file `file-binding` |
| `configuration-017` | `must` | Treat a replacement file, or its resolved target, inside a checkout as tracked for permissions, whether or not Git tracks it. | A symlink or untracked file cannot bypass the committed-layer limits. | Pull request review; golden file `replacement` |
| `configuration-018` | `must` | Reject a symlink redirect in the committed configuration path. | The committed file is the file in the checkout. | Pull request review; golden file `committed` |
| `configuration-019` | `must` | Reject a file that selects another layer, changes its own permissions, or supplies process context. | A file cannot widen its own authority. | Pull request review; golden file `file-authority` |
| `configuration-020` | `must` | Reject an unknown or forbidden key in every layer, including a key that a later layer shadows. | A hidden bad key cannot surface after an override is removed. | Pull request review; golden file `rejection` |
| `configuration-021` | `must` | Merge maps recursively by literal key and replace lists, including with an empty list, and scalars. | The result of a merge follows from the types alone. | Pull request review; golden file `merge` |
| `configuration-022` | `must` | Record the layer and the normalized source for each winning leaf value. | A reader can name the input that supplied any setting. | Pull request review; golden file `origin` |
| `configuration-023` | `must` | Make `config show` report each requested key's value and origin and mask every secret. | Inspection explains a value without exposing a secret. | Pull request review; golden file `show` |
| `configuration-024` | `must` | Make `config check` validate offline and report the source, key, and fix for each failure. | A user can correct a file without a service call. | Pull request review; golden file `check` |
| `configuration-025` | `must` | Load the configuration once per work command, and never for help or version. | A command works from one immutable snapshot. | Pull request review; golden file `load-once` |

### Environment names

Each name has one owner. The owner reads the name, and no other package does.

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

Reviewers check each rule against this page. The golden files listed in `enforced_by` will back each rule when issues 8 to 10 land them. Until then, the reviewer compares the change with the rule and records the evidence.

Each golden file uses a hermetic home, environment, and scratch worktrees. It gives each layer a distinct value for one repository-safe key and saves the value, layer, and normalized source. For each adjacent pair, removing the higher layer must bring back the lower layer's origin.
A reviewer checks the environment table against the environment reference: each name has one row and one owner.

## Exceptions

Help and version skip configuration file discovery. Protocol adapters consume only the runtime inputs that the registry assigns to them.

## Related

- [Standard for writing standards](standards.md)
- [Repository instructions](../../AGENTS.md)
