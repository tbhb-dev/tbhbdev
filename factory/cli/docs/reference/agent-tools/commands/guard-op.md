---
description: The 1Password account flag that shell calls and proposed writes need.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.3-astra
    effort: medium
    surface: exec
    session: sha-256-64:6b813b057127b081
    at: "2026-12-19T23:31:47Z"
status: stable
tags: [agent-tools]
title: Guard op
type: Reference
---

# Guard op

With a service account token or a Connect host and token pair, `guard-op` checks the account flag. Generated argument lists can supply the value at runtime.

Without a token, the 1Password app supports these administrative tasks under `guard-op`:

- List, inspect, or create vaults and items, and edit items.
- Grant, revoke, or list user and group access to vaults.
- Grant or revoke Connect vault access and inspect or list Connect servers.
- List, edit, or delete Connect tokens. Because token creation prints a bearer token, the guard refuses it even with output redirection.

App calls need a literal `--account` value matching the configured account. Each vault name must start with `host-`, `ops-`, `github-` or `afakt-`. Item commands require `--vault` and an explicit `--format human-readable`. The guard refuses app calls when the shell text contains command or process substitutions. Blocked options include `--reveal`, one-time passwords, JSON item details, and field selectors other than `--fields type=reference`.

For each shell call it authorizes through the app, `guard-op` appends the time, command arguments with values redacted, and working directory to `~/.local/state/tbhb/guard/op-admin.jsonl`. If the write fails, the guard refuses the call. The log marks shell calls as `authorized` and calls in proposed file contents as `proposed`. The guard records both events before execution.

In every directory, shell calls and proposed writes require the configured `[op] account` flag.
`PreToolUse` covers Claude `Bash` and `Write|Edit|MultiEdit|NotebookEdit`, Codex `Bash`/`shell`/`apply_patch` and Antigravity `run_command`/edit tools.
The guard scans shell files, Markdown shell fences, Python command expressions, and YAML command fields.
It allows unrelated edits to existing offenders.
`OP_ACCOUNT` alone doesn't pass the guard.
The module docstring lists the allowed command forms that the scanner misses.
Check the Codex `apply_patch` PreToolUse matcher live after install.
Its behavior remains unverified against Codex's documentation.
