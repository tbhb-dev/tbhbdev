---
type: Architecture Overview
title: Cross-cutting concepts
description: How the Go configuration loader resolves the GitHub timeout and records its origin.
tags: [architecture, go, config]
status: stable
---

# Cross-cutting concepts

## Configuration precedence and origin

The Go configuration loader reads files, environment bindings, and changed flags. The settings model starts with schema defaults and applies inputs in order of increasing precedence. Each valid override replaces the value and its origin, which records the layer and source that supplied it.

The [loader golden](../../../config/load/testdata/load.golden) follows `cli.github_timeout` as each layer adds a value. In the fixture, `$root` stands for the temporary directory used as both home and checkout root, while `$root/common` and `$root/git` are the shared Git directory and the directory for the current worktree. The system file is under the first absolute entry in `XDG_CONFIG_DIRS`, and the user file is under the default `.config` directory because the fixture supplies a relative `XDG_CONFIG_HOME`.

| Layer | Origin source | Effective seconds |
| --- | --- | --- |
| `defaults` | `schema` | `30` |
| `system` | `$root/system/tbhbdev/config.toml` | `1` |
| `user` | `.config/tbhbdev/config.toml` under `$root` | `2` |
| `repository` | `$root/.tbhbdev/config.toml` | `3` |
| `local` | `$root/common/tbhbdev/config.toml` | `4` |
| `worktree` | `$root/git/tbhbdev/config.worktree.toml` | `5` |
| `environment` | `TBHBDEV_GITHUB_TIMEOUT` | `6` |
| `flags` | `--github-timeout` | `7` |

The [generated environment reference](../reference/environment.md#settings-and-loader-controls) lists `TBHBDEV_GITHUB_TIMEOUT` as a duration with a `30s` default and all eight layers available. The TOML files supply integer seconds as `github_timeout` under `[cli]`. The loader converts `TBHBDEV_GITHUB_TIMEOUT=6s` to integer seconds and takes the changed `--github-timeout` flag as the final override. The schema accepts whole seconds from 1 to 600. After all eight inputs, `Config.Get("cli.github_timeout")` returns a value whose `Value` is the Go `int` `7` and whose `Origin` has layer `flags` and source `--github-timeout`.

The model validates every supplied value. The golden also sets `github_timeout = true` in the repository file while the flag is present. The load fails and names the key, the repository layer, and the file path in the diagnostic.
