---
description: The 1Password account flag that shell calls and proposed writes need.
generated:
  - role: generated
    harness: codex
    model: openai:gpt-6.3-astra
    surface: exec
    at: "2026-12-20T03:47:50Z"
status: stable
tags: [agent-tools]
title: Guard op
type: Reference
---

# Guard op

With a service account token or a Connect host and token pair, `guard-op` checks the account flag. Generated argument lists can supply the value at runtime.

Without a token, the guard refuses direct `op` calls. Use the absolute path to `tbhb-op-admin` in the same Python environment as the guard. Pass plain arguments separated by spaces. The guard refuses environment prefixes, quoting, substitutions, pipelines, redirects, and chained commands.

The wrapper supports these administrative tasks:

- List, inspect, or create vaults and items, and edit items.
- Grant, revoke, or list user and group access to vaults.
- Grant or revoke Connect vault access and inspect or list Connect servers.
- List, edit, or delete Connect tokens. Because token creation prints a bearer token, the wrapper refuses it.

Administrative calls need a literal `--account` value matching the configured account. Each vault name must start with `host-`, `ops-`, `github-` or `afakt-`. Item commands require `--vault` and an explicit `--format human-readable`. The wrapper refuses `read`, `inject`, `run`, `--reveal`, `--otp`, `--fields` and JSON item output.

Before it starts `op`, the wrapper appends the time, command arguments with values redacted, and working directory to `~/.local/state/tbhb/guard/op-admin.jsonl`. If the write fails, the wrapper refuses the call.

## Sign in as agent-admin

On the coordinator Mac only, set `admin_email` under `[op]` in the coordinator user's private `tbhbdev/config.toml` to the agent-admin member's email address. Keep `account` set to the sign-in address. Run the CLI installer as that user to install the scripts and the launch agent. The wrapper looks for the 1Password CLI in the Homebrew and system binary directories.

The operator runs `~/.local/bin/op-admin-signin` in their own terminal as the coordinator user. The 1Password CLI prompts for the Secret Key and account password on first use. Never send credentials or session tokens to an agent. The wrapper sets [the CLI environment variables](https://developer.1password.com/docs/cli/environment-variables/) to disable desktop integration and use only the `.config/op-admin` directory in the coordinator user’s home (mode `0700`). It checks ownership and permissions on that directory and its `session` file (mode `0600`) and verifies the member email before each call.

The launch agent runs `tbhb-op-admin whoami` every ten minutes. This status check takes no extra arguments and prints no account details. The job records the time and result in `~/.local/state/tbhb/guard/op-admin-keepalive.log`. [Manual sessions](https://developer.1password.com/docs/cli/sign-in-manually/) expire after 30 minutes of inactivity. Sleep can interrupt the checks. If the wrapper exits with status 3, relay the instruction to run `~/.local/bin/op-admin-signin` once to the operator.

## Guard checks

In every directory, shell calls and proposed writes require the configured `[op] account` flag.
`PreToolUse` covers Claude `Bash` and `Write|Edit|MultiEdit|NotebookEdit`, Codex `Bash`/`shell`/`apply_patch` and Antigravity `run_command`/edit tools.
The guard scans shell files, Markdown shell fences, Python command expressions, and YAML command fields.
It allows unrelated edits to existing offenders.
`OP_ACCOUNT` alone doesn't pass the guard.
The module docstring lists the allowed command forms that the scanner misses.
Check the Codex `apply_patch` PreToolUse matcher live after install.
Its behavior remains unverified against Codex's documentation.
