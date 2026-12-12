---
type: Design Appendix
title: tbhbdev-next
description: Root command manual page for the tbhbdev-next Go CLI.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->
<!-- cspell:words tracestate -->

# tbhbdev-next

## Name

`tbhbdev-next`: Go command-line tool for the `tbhbdev` factory and repository workflows.

## Synopsis

`tbhbdev-next [global-flags] <command> [subcommand] [flags] [args]`

## Description

`tbhbdev-next` is the Go destination for the Python `tbhbdev` CLI, covering agent orchestration, hooks, wrappers, and repository workflows.

The skeleton release (`v0.1.0`) provides root help and `--version` (`-V`). The next release adds four read-only leaves: `version view`, `config show`, `config check`, and `repo view`.

Commands follow `<noun> <verb>` or `<noun> <noun> <verb>`. Group roots are not runnable. Dispatch resolves the command path and class (new result command, ported result command, hook, or wrapper) before parsing result flags.

## Options

| Flag | Type | Default | Env var | Config key | Description |
| --- | --- | --- | --- | --- | --- |
| `-h`, `--help` | bool | `false` | None | None | Show help text and exit `0`. |
| `-V`, `--version` | bool | `false` | None | None | Show binary, version, and commit and exit `0`. |
| `--format` | enum (`human`, `plain`, `json`) | Resolved from env, agent marker, or TTY | `TBHBDEV_OUTPUT` | `output.format` | Select output format. |
| `--json` | bool | `false` | `TBHBDEV_OUTPUT` | `output.format` | Shorthand for `--format=json`. |
| `--plain` | bool | `false` | `TBHBDEV_OUTPUT` | `output.format` | Shorthand for `--format=plain`. |
| `--no-user-config` | bool | `false` | `TBHBDEV_NO_USER_CONFIG` | `load.no_user_config` | Skip system and user configuration files. |

## Subcommands

- [`admin`](admin.md): administrative requests
- [`adr`](adr.md): architecture decision records
- [`agent`](agent.md): agent configuration and execution
- [`analytics`](analytics.md): analytics database and contract checks
- [`app`](app.md): GitHub App tokens and cooldowns
- [`bazel`](bazel.md): Bazel wrapper execution
- [`branch`](branch.md): orphan branch management
- [`brief`](brief.md): build launch briefs
- [`build`](build.md): build summaries
- [`bundle`](bundle.md): bundled agent runs
- [`cli`](cli.md): CLI installation
- [`config`](config.md): configuration inspection and validation
- [`cue`](cue.md): CUE path inspection
- [`document`](document.md): document stamping
- [`escalation`](escalation.md): escalation records
- [`gh`](gh.md): GitHub CLI shim
- [`guard`](guard.md): fail-closed policy guards
- [`harness`](harness.md): agent harness environment wrapper
- [`hook`](hook.md): lifecycle hooks and installation
- [`host`](host.md): host checks, repair, and execution
- [`identity`](identity.md): commit identity and attribution
- [`issue`](issue.md): issue tracking and audits
- [`loop`](loop.md): factory loop conformance and improvement
- [`monorepo`](monorepo.md): monorepo mapping, import, and checks
- [`pr`](pr.md): pull request operations
- [`repo`](repo.md): repository inspection and configuration
- [`review`](review.md): pull request reviews and threads
- [`run`](run.md): active agent run lifecycle
- [`secret`](secret.md): secret storage and access
- [`session`](session.md): session recording, export, and archives
- [`slot`](slot.md): agent admission slots
- [`ssh`](ssh.md): SSH transport service and execution
- [`version`](version.md): build version reporting
- [`workflow`](workflow.md): CI workflow reruns
- [`worktree`](worktree.md): worktree cleanup

## Input

Reads `argv` for command path, flags, and arguments. Probes `stdin` separately from `stdout` and `stderr`. Non-terminal `stdin` never blocks on a prompt. Hooks decode harness payloads on `stdin`.

## Output

- Text: styled output on a terminal, or plain text on a pipe or when `NO_COLOR`, `TERM=dumb`, `--plain`, or `TBHBDEV_OUTPUT=plain` is active. Help stays textual even with `--json`. Root `--version` plain output prints binary, version, and commit.
- `--json`: compact JSON on `stdout` for structured reads. Agent markers (`AI_AGENT`, `CLAUDECODE`) select compact JSON for structured reads and short plain text for acknowledgements. Root `--version` JSON v1 fields: `schema_version`, `version`, `commit`.

Diagnostics and progress go to `stderr`. JSON errors on `stderr` include `code`, `message`, `hint`, and exit class.

## Exit status

- `0`: success or help.
- `1`: flag, configuration, budget, deadline, or HTTP failure for new result commands, and `pre-push-guard` Git hook refusal.
- `2`: user interruption for new result commands, and guard block or fail-closed hook startup failure.
- `3`: `admin` refusal on ported result commands.
- `4`: missing credential or HTTP `401` on authenticated read for new result commands.
- `64`: legacy usage failure where preserved by a ported command.
- `75`: stale note on ported result commands.
- Wrappers pass through the child exit status.

## Environment

- Output: `TBHBDEV_OUTPUT`, `AI_AGENT`, `CLAUDECODE`, `NO_COLOR`, `TERM`.
- Configuration and paths: `TBHBDEV_CONFIG`, `TBHBDEV_NO_USER_CONFIG`, `HOME`, `XDG_CONFIG_HOME`, `XDG_CONFIG_DIRS`, `XDG_DATA_HOME`, `XDG_STATE_HOME`, `XDG_CACHE_HOME`.
- Git overrides ignored by config discovery: `GIT_DIR`, `GIT_WORK_TREE`, `GIT_COMMON_DIR`.
- Telemetry: `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_RESOURCE_ATTRIBUTES`, `OTEL_SDK_DISABLED`, `TBHB_TELEMETRY_ALLOW_HOSTS`, `TBHB_TELEMETRY_ENDPOINT`, `TRACEPARENT`, `TRACESTATE`.

## Files

- System config: `$SYS/tbhbdev/config.toml` (first absolute `XDG_CONFIG_DIRS` entry, default `/etc/xdg/tbhbdev/config.toml`).
- User config: `$XDG_CONFIG_HOME/tbhbdev/config.toml` (fallback `$HOME/.config/tbhbdev/config.toml`).
- Committed repository config: `ROOT/.tbhbdev/config.toml`.
- Repository-local config: `COMMON/tbhbdev/config.toml`.
- Worktree config: `GITDIR/tbhbdev/config.worktree.toml`.
- Replacement file: path given in `TBHBDEV_CONFIG` (replaces layers 2 to 6).

## Configuration

Loads one immutable snapshot across eight precedence layers: schema defaults, system, user, committed repository, repository-local, worktree, environment, and explicitly changed flags. Help and `--version` skip configuration loading.

## Examples

```sh
tbhbdev-next --help
tbhbdev-next --version
tbhbdev-next --no-user-config config check
tbhbdev-next --json version view
```

## Errors

- Conflicting `--json`, `--plain`, or `--format` flags or unknown `TBHBDEV_OUTPUT` modes exit `1` with a diagnostic on `stderr`.
- Unknown commands suggest a spelling correction without executing and exit `1`.
- Malformed, unreadable, or undeclared-key configuration files fail with file, key, reason, and a `tbhbdev-next config check` hint, exiting `1`.

## See also

[Command index](README.md) · [`version`](version.md) · [`config`](config.md) · [`repo`](repo.md) · [Design overview](../README.md) · [Command tree](../S-command-tree.md) · [Output and errors](../C-output-and-errors.md) · [Configuration](../D-configuration.md)

## Notes

- Replaces Python `tbhbdev` root entry point (`factory/cli/src/tbhbdev/cli.py`, `command.py`).
- Specified by [Design overview](../README.md), [Commands and tests](../B-commands-and-tests.md), [Output and errors](../C-output-and-errors.md), [Configuration](../D-configuration.md), [Configuration standard](../D-config-sources.md), [Environment reference](../D-environment.md), [UX standards](../Q-ux-standards.md), [Command tree](../S-command-tree.md), [Command vocabulary](../S-command-vocabulary.md), and [Port map](../I-port-map.md).
