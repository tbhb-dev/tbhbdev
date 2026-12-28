---
description: Git hooks, user-level harness hooks, the GitHub command-line tool shim, and the ccstatusline pin.
status: stable
tags: [agent-tools]
title: Install
type: Reference
---

# Install

`install` installs the git hooks and the user-level harness hooks.

Run `tbhbdev install cli REVISION` to upgrade the command-line tool. The installer checks the new executable's version, has it try to install the `tbhbdev-next` release that build pins (a missing release only warns) and refresh the user-level harness configurations, and sends an empty event to its `guard-gh-poll` hook before replacing the live symlink. A failed probe leaves the current executable in place, and the refreshed hook files stay. If the refresh fails, correct the reported configuration error and repeat the install. Sessions that cache hook commands at startup need to restart to load the refreshed commands.

Run `tbhbdev install supervise [--interval SECONDS] COMMAND...` to run a loop on a host. It runs `tbhbdev COMMAND...` through the live entry point, waits for the pass to exit, sleeps for the interval (60 seconds by default) and starts the next pass. A running pass finishes on the install it started with, so `install cli` can switch the entry point at any time. The next pass loads the new install, and the supervisor prints `supervise: reload OLD -> NEW` when the install changed. The supervisor stops with the status of the first pass that exits nonzero, or with 1 when the entry point is missing. It does not yet restart only the loops whose code changed.

Run `tbhbdev install` once on each host, from a clone of a tbhb-dev repository.
It installs Git hooks, updates harness settings and installs the tools those hooks use.

- It installs that clone's git hooks into `$(git rev-parse --git-common-dir)/hooks`, which every worktree of the clone shares.
  The pre-push guard runs before prek and refuses pushes when `tbhbdev` is missing from PATH. prek runs pre-commit and pre-push, and three shims run `tbhbdev identity` for prepare-commit-msg, commit-msg and post-commit.
  Without `tbhbdev` on PATH, the shims block a commit in a tbhb-dev repository and do nothing elsewhere.
  The installer waits up to 15 seconds for the hooks directory lock and can remove a lock after its owner exits.
  If `core.hooksPath` redirects Git, the installer warns and skips the clone's hooks.
- It merges the hooks into each harness's user-level config: `settings.json` in `$CLAUDE_CONFIG_DIR` or `.claude` in `$HOME` for Claude Code, `hooks.json` in `$CODEX_HOME` or `.codex` in `$HOME` for Codex, and `.gemini/config/hooks.json` in `$HOME` for Antigravity.
- It records Codex's trust for the hooks it wrote.
  Codex runs a hook only when `config.toml` in `$CODEX_HOME` holds a trusted hash for it, so install sets `trusted_hash` under `[hooks.state."<key>"]` for each hook of its own, which is the trust `/hooks` grants a person.
  Entries for other hooks are unchanged, and so is the rest of `config.toml`, comments included.
  A hook whose command changes loses its trust, since the hash covers the command.
  The hash for a group with no matcher (`SessionStart`, `SubagentStart`) leaves `matcher` out, which nobody has checked against Codex yet.
  A live check after merge confirms it.
  If Codex hashes `"matcher": null` or `""` instead, those two hooks show as untrusted again.
  When a hook of its own moves to a new position, install removes the entry for the old one.
  A new `config.toml` is readable by the user only, an existing one keeps its mode, and one that isn't valid TOML is reported and left alone.
  One edit records both hook trust and the `SSH_AUTH_SOCK` setting below.
- It sets `SSH_AUTH_SOCK` to the empty string for every agent command, in the `env` object of Claude Code's `settings.json` and in `shell_environment_policy.set` of Codex's `config.toml`, so an agent's command doesn't connect to the 1Password SSH agent and prompt the operator.
  Host provisioning sets the variable for the account an agent runs as, but gives the operator's own account no harness environment, so `install` is the only thing that sets it there.
  It keeps every other key of both files, and the comments and layout of `config.toml`.
- It writes the `gh` shim, an executable `gh` in `$XDG_DATA_HOME/tbhbdev/agent-bin`, where `XDG_DATA_HOME` defaults to `.local/share` in the home directory.
  It also writes an `ssh` there that runs the next `ssh` on `PATH` with `IdentityAgent` set to `none`, so ssh in an agent session doesn't reach the 1Password SSH agent, whatever the user's ssh config says.
  `BatchMode` stays the caller's choice.
  A `SSH_AUTH_SOCK` that isn't the 1Password socket is kept, and the caller's own `-o IdentityAgent` doesn't override the shim.
  A login as `agent` or `ops` uses the machine's session key, if the machine has one and the caller names no other key.
  A key with a default name, such as `id_ed25519`, doesn't count as another key, because beside a session key it belongs to the person. The session key goes before it, even if the ssh config names it.
  Without the shim, ssh would offer its default keys, which belong to the person.
  `scp` and `sftp` get the same shim, because on macOS and Ubuntu they start `/usr/bin/ssh` directly. A caller's own `-S` overrides that.
  The installer leaves an `ssh`, `scp`, or `sftp` there that it didn't write.
  `-J` starts a second ssh that skips the shim, and so does a program that starts `/usr/bin/ssh` itself.
  Claude Code's SessionStart hook puts the directory first on `PATH`, so a session started before the install doesn't get it.
  It also writes the pinned `tbhbdev-next` release asset there, and `cutover-report` looks for it in that directory before it searches `PATH`, so an operator's shell needs no `PATH` change.
  `install --hooks-only`, which `install cli` runs, writes that asset too. If the release isn't published yet, `install` warns and carries on, and a later install writes the asset.
- It pins `ccstatusline` for Claude Code.
  A `statusLine.command` of exactly `bunx -y ccstatusline@latest`, with or without the `PATH` and `COLUMNS` prefix, asks the registry on every refresh.
  Install replaces it with a pinned copy.
  Each run stages `bun add --exact --ignore-scripts ccstatusline@2.2.33` in its own temporary directory beside `$XDG_DATA_HOME/tbhbdev/ccstatusline/2.2.33`, so two installers never share files.
  The staged package must pass the same check a later run applies.
  Then the directory moves into place.
  If `bun` fails or times out, no install appears at the final path, and the next run installs again.
  A run reuses an install only when the package files hash to a digest pinned in the code.
  A symlink on the path from the install root to the package fails the check, and so does any file change.
  A failed check makes the run install again.
  The command runs the installed script through `node`, and the `COLUMNS` fallback stays.
  Install backs up `settings.json` before replacing it.
  It reads `settings.json` again just before the replace and aborts if the file differs from what install read first, so an edit made during the install stays and install reports it.
  An edit in the instant between that read and the replace disappears from the new file, and the backup keeps the earlier text.
  Install rewrites a command it wrote earlier, whatever the `node` path or version, but only when the command matches the installer's own form exactly.
  That form has an absolute `node` path, the installer's quoting and the script under a version directory of `ccstatusline`.
  A version bump replaces the old command on the next install, and the old version directory stays on disk.
  You can delete it.
  Install leaves the other keys of `settings.json` alone, along with any other command and any config with no status line.
  Without `node` on `PATH` it prints why and leaves the old command.
  Without `bun` it does the same, unless a complete install exists, and then it replaces the command without `bun`.
  The registry metadata for 2.2.33 has an empty dependency list (`npm view ccstatusline@2.2.33 dependencies`), and a clean `bun add` of it creates only `node_modules/ccstatusline`.
  The exact version plus the digest cover everything the install fetches.

It never prompts, runs `op` or needs the 1Password app, so configuration management can run it unattended, and a second run doesn't change anything.
Each hook command it writes ends in `# tbhbdev install`.
A rerun replaces entries that carry the installer marker and keeps other entries in place.
Before it changes a config, `config.toml` included, it saves the old one beside it as `<name>.tbhbdev-backup.<time>`.
`--dry-run` previews a manual installation without writing changes. It cannot be combined with `--hook`.

For Claude Code it also installs `state-guard` (PreToolUse for Bash, Write and Edit, plus SessionStart) and `session-context` (SessionStart), each with a 10 second timeout.
Their private values come from an optional `[harness]` table in the user config, and a missing table or key turns off the check that needs it, never blocks:

```toml
[harness]
rule = "Example rule: a status claim carries its evidence."   # SessionStart text
hosts = ["example-a=peer Mac", "example-b=Linux VM", "example-c"]   # "name=role"
```

The commit check runs without config.
The command guard checks arguments for trailers and sign-off flags.
Message bodies in here documents or `-F` files pass this guard.
The commit-msg identity check catches trailers in those bodies.

These user-level hooks run in every repository.
Before acting, the identity, pull request, approval guard, and install hooks check that `origin` names a tbhb-dev repository on GitHub.
Outside a repository, the identity record hook still writes the session's record to the user's store under `~/.local/state/tbhbdev/tbhbdev-state`.
Both `state-guard` and `session-context` run regardless of origin.
At SessionStart, Claude Code runs `tbhbdev install --hook`, which puts the `gh` shim first on PATH for the session's commands and reinstalls the git hooks of the worktree the session starts in.
Its PostModelSwitch hook records a `/model` switch, so a commit in the next turn credits the new model.

The agent commands create a worktree state directory at `$(git rev-parse --git-dir)/tbhbdev-state`, so sessions in two worktrees of one clone keep separate state.
