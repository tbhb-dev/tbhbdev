---
type: Design Appendix
title: Configuration standard
description: Resolve the eight layers, restrict repository settings and explain each winning value.
tags: [cli, go, config, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Configuration standard

[Design overview](README.md)

<!-- cspell:words koanf stdlib -->

## Purpose

Explain which input supplied each setting across hosts and worktrees.

## Scope

Draft for `docs/standards/configuration.md` (S6). The standard covers macOS and Linux. Use the schema to look up names, types, defaults, owners, and permitted sources. Only `factory/config/load` reads the environment, flags, and files for the model. Other config packages operate on supplied values. [Model, validation, and migration](D-configuration.md)

## Rules

1. On both operating systems, pass `load` the worktree root (`ROOT`), absolute Git directory (GITDIR) and common directory (COMMON), or none. Hooks use the same stdlib walker in `internal/adapters/worktree`. Walk up to the nearest `.git` directory or `gitdir:` file. Resolve relative `gitdir` paths against the containing directory, even outside `ROOT`. Resolve `commondir` at GITDIR, defaulting to GITDIR. A submodule has its own root. At a Git directory (valid `HEAD`, objects and refs under COMMON), stop with no layers 4 to 6, even inside `.git/` or a nested bare repo. Skip those layers outside Git. Fail on bad or unreadable metadata.

| Layer | Exact source on macOS and Linux | Permitted keys |
| --- | --- | --- |
| 1. Defaults | Embedded schema | Every key with a declared default |
| 2. System | `SYS/tbhbdev/config.toml`, where `SYS` is the first absolute entry in colon-separated `XDG_CONFIG_DIRS`, or `/etc/xdg` | Registry keys with a file binding |
| 3. User | `$XDG_CONFIG_HOME/tbhbdev/config.toml`, or `$HOME/.config/tbhbdev/config.toml` for unset, empty, or relative `XDG` home | File-bound keys |
| 4. Committed repository | `ROOT/.tbhbdev/config.toml` | Explicit repo-safe allowlist. Start with `cli.github_timeout`. All new keys default to denied here. |
| 5. Repository-local | `COMMON/tbhbdev/config.toml` | File-bound keys, shared across this repository's worktrees |
| 6. worktree | `GITDIR/tbhbdev/config.worktree.toml` | File-bound keys for this worktree |
| 7. Environment | Process environment | Only the registered binding for each name |
| 8. Flags | Command `argv` | Only registered, explicitly changed flags. A parser default has no effect. |

2. File-bound keys can include credential *references* and credential paths in layers 2, 3, 5, and 6. Raw secrets have no file binding. In layer 4, reject secrets and their references, including credential paths or nested entries such as `analytics.password_file`. Check the layer before merging. Forbid redirects through a symlink in the committed config path. The format version in a file is metadata. A file can't select another layer, change its own permissions, or supply process context. Reject unknown or forbidden keys even when shadowed.

3. `TBHBDEV_CONFIG`, when nonempty, names one required TOML file relative to the invocation directory or absolute. It replaces layers 2 to 6. `load` supplies the selected path from its parsed controls. The command checks both the supplied path and its resolved target in their own worktrees. Treat either path inside a checkout as tracked for permissions, including untracked files. Pass this restriction to `load` as a boolean. Resolve both paths directly. A missing, unreadable, or invalid replacement fails. With `--no-user-config`, skip layers 2 and 3. Agent and CI invocations that need an isolated host configuration use this switch. Its environment spelling is `TBHBDEV_NO_USER_CONFIG` (true/false, default false). Resolve the explicitly changed flag first, including `--no-user-config=false`. Replacement still selects the file from that variable with the switch on. Read the controls once before discovery. Ignore `GIT_DIR`, `GIT_WORK_TREE` and `GIT_COMMON_DIR`. Defaults, ordinary environment bindings, and changed flags still apply.

4. Migrate supported old file versions in memory. Check key names, allowed layers, and native types on each input. Merge maps recursively by literal key, replace an entire list (including with an empty list), and replace scalars. Keep each winning leaf's layer and source. Distinguish absent from empty and zero by type. Ignore missing optional files, fail on a present malformed or unreadable file, then check the complete snapshot. Load once per work command. `config show` reports origins and masks secrets. `config check` reports the source, key, and fix offline. [Environment bindings and coverage](D-environment.md)

5. Resolve the Go quota request through these same layers, including in skip and replacement modes. In an agent session, the Python reservation helper reads the operator quota from the same file as the ordinary shim in either mode. `config show` reports the Go snapshot values and origins. Reservation diagnostics report the enforced values and origins after the helper applies the smaller hourly limit and larger core floor. [Quota adapter](N-adapters.md)

## How it's checked

Issues 8 to 10 use a hermetic home, environment, and scratch worktrees. Give each layer a distinct value for the same repo-safe key. Save value, layer, and normalized source in each golden. For each adjacent pair, remove the higher layer and assert the lower origin reappears.

| Golden | Other assertion |
| --- | --- |
| Defaults only | With no files or overrides the timeout is `20s` from defaults. |
| System | Select the first absolute `XDG` system entry. Empty or relative-only lists use the default path. |
| User | Exercise explicit `XDG` home and both OS home fallbacks. Skip mode removes both host files. |
| Committed | The loader selects a repository-safe setting over a lower-priority value. A token, reference or credential path fails here even with a later valid override. |
| Repository-local | Both linked checkouts see the common file. Nested map leaves keep independent origins. |
| worktree | Assign different values in two worktrees. A list and an empty list replace their predecessors. Check the primary tree too. |
| Environment | Distinguish unset, empty, zero, and malformed bindings. Verify the replacement file alone, replacement plus skip, tracked, untracked and cross-worktree symlink restrictions and missing replacement. |
| Flags | Explicit false and supplied values win. Unchanged defaults preserve the prior origin. |

Issue 12c connects the resolver and loader. Issue 13 checks inspection and redaction. The cached boundary checks reject IO, `koanf` and decoder imports anywhere in `factory/config` except `load`. U2 checks the generated reference. The fixture uses Git 2.56.0, a clean configuration, and a test commit identity.

```sh
git init -q -b main primary
git -C primary commit --allow-empty -m initial
git -C primary worktree add -b linked ../linked
for tree in primary linked; do
  git -C "$tree" rev-parse --path-format=absolute --git-dir --git-common-dir --show-toplevel
done
git -C linked config --worktree bootstrap.probe before
git -C primary config extensions.worktreeConfig true
git -C linked config --worktree bootstrap.probe linked
git -C primary config --worktree bootstrap.probe primary
for tree in primary linked; do git -C "$tree" config --show-origin --get bootstrap.probe; done
```

Compare the resolver triple to `rev-parse` below the root in primary, linked, submodule and external-gitdir fixtures with Git overrides cleared. Check no top level inside `.git/`, a nested bare repo, or outside Git. Repeat with poisoned overrides. Primary returned `primary/.git` twice. Linked returned `primary/.git/worktrees/linked`, `primary/.git` and its own root. The first `config --worktree` write failed across linked worktrees. After enabling the extension the two values came from separate `config.worktree` files in those Git directories. Directory discovery worked before the extension ran. The command-line tool uses its own TOML names and leaves Git's extension and config files alone.

## Exceptions

Help and version skip config file discovery. Protocol adapters consume only the runtime inputs assigned to them in the registry.

## Related

[Configuration model](D-configuration.md) · [Validation choice](D-validation.md) · [Environment reference](D-environment.md) · [Standards index](Q-standards.md)
