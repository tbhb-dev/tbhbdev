---
description: The hook that blocks GitHub polling, force pushes and git hook bypasses.
generated:
  - role: generated
    harness: claude-code:2.1.330
    model: anthropic:claude-sonnet-5-6
    effort: high
    surface: sdk-cli
    session: sha-256-64:7ffedc578302e7c5
    at: "2026-12-29T15:11:54Z"
status: stable
tags: [agent-tools]
title: Guard GitHub polling
type: Reference
---

# Guard GitHub polling

`guard-gh-poll` is a PreToolUse hook that blocks GitHub polling and unsetting the 1Password service account token's variable.
It allows `gh run list --limit 1` and a list endpoint with `per_page=1`.

`guard-gh-poll` also denies git hook bypasses: `git -c core.hooksPath`, writing `core.hooksPath` and `--no-verify`.
Reads of the key pass.
It denies a nonempty `SKIP` or `PREK_SKIP` for a git command that runs hooks, such as `git commit`, set in front of the command, through `env`, or through `export` or `declare -x` earlier in the same command line.

## Review runs

In a review run, whatever its harness, `guard-gh-poll` allows only a fixed list of commands and refuses everything else.
A review reads the change, and CI runs the tests, builds, and linters.
The list is in `factory/cli/src/tbhbdev/guard/review_commands.py`, and its file and shell commands are in `factory/cli/src/tbhbdev/content/review_commands.py`:

- reading files, such as `cat`, `rg`, `find` and `sed`, without the options that change files or run programs
- reading Git, such as `git diff`, `git log` and `git show`
- reading GitHub with `gh`, such as `gh pr view`, `gh pr checks` and `gh run view`
- `tbhbdev review`, which checks and posts the review

The hook adds each command to `RUN.commands.jsonl` beside the run's log, one JSON object per line: `time` in Unix seconds, `command`, and `refused`.
The list prevents mistakes. It doesn't isolate the run.
