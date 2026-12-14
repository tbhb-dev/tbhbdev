---
type: Architecture Overview
title: Cross-cutting concepts
description: How the Go configuration loader resolves the GitHub timeout and records its origin.
tags: [architecture, go, config]
status: stable
---

# 8. Cross-cutting concepts

## Configuration precedence and origin

Go configuration starts with schema defaults and applies overrides in order of increasing precedence. Each valid override replaces the value and its origin, which records the layer and source that supplied it.

The table follows `cli.github_timeout` through the first eight rows of the [loader golden](../../../factory/config/load/testdata/load.golden). In the fixture, `$root` serves as both home and checkout root, with `$root/common` as the shared Git directory and `$root/git` as the directory for the current worktree. For the system file, the loader uses the first absolute entry in `XDG_CONFIG_DIRS`. A relative `XDG_CONFIG_HOME` sends the user file to the default `.config` directory.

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

## Typed value and validation

File values use `github_timeout` under `[cli]` and must be integers from 1 to 600 seconds. The [generated environment reference](../../../factory/cli/docs/reference/environment.md#settings-and-loader-controls) lists `TBHBDEV_GITHUB_TIMEOUT` as a duration with a `30s` default and all eight layers available. Here, `TBHBDEV_GITHUB_TIMEOUT=6s` becomes `6`. With the flag set, `Config.Get("cli.github_timeout")` returns the Go `int` `7` in `Value`, with layer `flags` and source `--github-timeout` in `Origin`.

A repository value of `true` still fails.

```text
cli.github_timeout (repository $root/.tbhbdev/config.toml): want an integer, got bool
```
