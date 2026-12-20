---
description: The 1Password account flag that shell calls and proposed writes need.
generated:
  - role: generated
    harness: codex
    model: openai:gpt-6.3-astra
    surface: exec
    at: "2026-12-20T04:46:19Z"
status: stable
tags: [agent-tools]
title: Guard op
type: Reference
---

# Guard op

With a service account token or a Connect host and token pair, `guard-op` checks the account flag. Generated argument lists can supply the value at runtime.

Without a token, the guard refuses direct `op` calls. Use the absolute path to `tbhb-op-admin` in the same Python environment as the guard. Pass plain arguments separated by spaces. The guard refuses environment prefixes, quoting, substitutions, pipelines, redirects, and chained commands.

You can use the wrapper for these administrative tasks:

- List, inspect, or create vaults and items, and edit items.
- Grant, revoke, or list user and group access to vaults.
- Grant or revoke Connect vault access and inspect or list Connect servers.
- List, edit, or delete Connect tokens. Because token creation prints a bearer token, the wrapper refuses it.

Administrative calls need a literal `--account` value matching the configured account. Each vault name must start with `host-`, `ops-`, `github-` or `afakt-`. Item commands require `--vault` and an explicit `--format human-readable`. The wrapper refuses `read`, `inject`, `run`, `--reveal`, `--otp`, `--fields` and JSON item output.

Before each administrative call, the wrapper appends the time, command arguments with values redacted, and working directory to `/Users/opadmin/.local/state/tbhb/guard/op-admin.jsonl`. If the write fails, the wrapper refuses the call. Status checks go to the separate keepalive log.

## Sign in as `agent-admin`

<!-- cspell:words opadmin NOSETENV -->

On the coordinator Mac, the operator creates a dedicated standard user named `opadmin` with a private home at `/Users/opadmin` (mode `0700`). Keep agents out of this account.

Install the 1Password command-line tool at `/Users/opadmin/.local/bin/op`. Protect the entire installation from coordinator writes, including Python and its dependencies.

In both accounts, set `account` to the sign-in address and `admin_email` to the `agent-admin` member address under `[op]` in `.config/tbhbdev/config.toml`. Run `tbhbdev install cli REVISION` in each account from a trusted installation. Only `opadmin` gets the sign-in script and the wrapper that checks permissions. The coordinator gets a client and a launch agent.

Use `visudo` to grant the coordinator only the following command. Replace `coordinator` with the local username. The client sends arguments through standard input to keep values out of the sudo command log. Keep the default environment reset and remove any broader sudo access to `opadmin`.

```text
coordinator ALL=(opadmin) NOPASSWD: NOSETENV: /Users/opadmin/.local/bin/tbhb-op-admin ""
```

The operator signs in from a private terminal as `opadmin` with `/Users/opadmin/.local/bin/op-admin-signin`. On first use, enter the Secret Key and password at the prompts.

Never send credentials or session tokens to an agent.

The wrapper [disables desktop integration](https://developer.1password.com/docs/cli/environment-variables/) and checks ownership and permissions on `.config/op-admin` (mode `0700`) and its `session` file (mode `0600`) in the dedicated account. It verifies the member email before each call.

Every ten minutes the coordinator’s launch agent runs `tbhb-op-admin whoami` without extra arguments or account output. Find the time and result in `~/.local/state/tbhb/guard/op-admin-keepalive.log` on the coordinator account. [Manual sessions](https://developer.1password.com/docs/cli/sign-in-manually/) expire after 30 minutes of inactivity. Sleep can interrupt the checks. Operators observed a hard limit of seven days from sign-in on the administrator VM. Activity can't extend that limit. The exact lifetime on macOS remains unverified. If the wrapper exits with status 3, ask the operator to sign in again as `opadmin`.

## Guard checks

In every directory, shell calls and proposed writes require the configured `[op] account` flag.
`PreToolUse` covers Claude `Bash` and `Write|Edit|MultiEdit|NotebookEdit`, Codex `Bash`/`shell`/`apply_patch` and Antigravity `run_command`/edit tools.
The guard scans shell files, Markdown shell fences, Python command expressions, and YAML command fields.
It allows unrelated edits to existing offenders.
`OP_ACCOUNT` alone doesn't pass the guard.
The module docstring lists the allowed command forms that the scanner misses.
Check the Codex `apply_patch` PreToolUse matcher live after install.
Its behavior remains unverified against Codex's documentation.
