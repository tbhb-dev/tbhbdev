---
description: Agent isolation constraints, coordination, and cleanup.
generated:
  - role: generated
    harness: claude-code:2.1.330
    model: anthropic:claude-opus-5-6
    effort: high
    session: sha-256-64:1d6335e9de5e554e
    at: "2026-12-29T17:50:42Z"
status: stable
tags: [agent-tools]
title: Agent isolation limits
type: Reference
---

# Agent isolation limits

Run-host runs git in a run clone only during `clone_run` and `create`, before launch. After the harness starts, run-host never runs git in that clone. The controller's `diff` command can read committed work there through the run account's SSH connection. An operator who runs `git add -A` or `git stash` in a run clone can run a nested repository's clean filter. The port never runs those commands in a run clone.

Run-host checks out `agent/NAME` for a build and leaves upstream tracking unset. Each run clone gets a `reference-transaction` hook pinned to the run branch and starting commit. In prepared transactions, it refuses updates to other local branches. Each new run branch tip must descend from the start unless the build uses `--start-ref`. Git's files backend can rename a branch without reporting a prepared transaction. The reference-transaction hook permits deletion of the run branch. It also permits updates to tags, remote-tracking refs, the stash, and detached `HEAD`. The pre-push hook allows the run branch as the branch destination, or the branch that `--start-ref` specifies. Run-host turns off hooks for its own Git commands.

Every `agent launch` run has the account’s full access. It can read the 1Password Connect token for the account. The run can read or write anything that the account can read or write. Codex, Claude and agy use this behavior for both build and review profiles. The agent account supplies the boundary. A child can leave the process group and keep running after the run ends.

- A run can read other runs' temp directories.
- Build runs have access to the account's `gh` token and Docker config.
- A run's tools can read its private Codex auth file.
- The agent can write the final answer file.
- Run-host sets Codex's `web_search` mode and removes the private `CODEX_HOME` at finish. It has no separate web search store or cleanup for any state that Codex or its provider keeps outside that home.

The coordinator traced every git process that the Codex parent starts, with every Git plant from the regression tests present. With codex-cli 0.166.0 on macOS and 0.164.0 on Linux, each session started 12 git processes before any tool call: `rev-parse HEAD` (3), `rev-parse --git-dir` (2), `rev-parse --abbrev-ref HEAD` (2), `remote get-url origin` (2), `remote -v` (1), `config --null --get core.fsmonitor` (1) and `status --porcelain` (1). Each one used Codex's own `-c safe.bareRepository=explicit -c core.hooksPath=/dev/null -c core.fsmonitor=false`. None started after a tool call. Version 0.164.0 also cloned its plugin repository into `CODEX_HOME`'s temp directory and ran `git maintenance run --auto` there. Re-check these observations on every Codex upgrade.

Launch a run with a local prompt file:

```sh
tbhbdev agent launch --host example-linux --repo example-org/example-repo --model example-model --effort high --profile build example brief.md
tbhbdev agent status example
tbhbdev agent wait example
```

Reviews accept `--ref` and resolve it before launch. `--schema` streams a JSON schema beside the prompt. Claude requires `--reason` and accepts `--claude-source` to select a configured capacity source. The deprecated `--claude-profile` alias still works and emits a warning. Use a `gemini-*` model for agy, or pass `--allow-non-gemini`. `--account` selects the OS account configured for the host.

Each run gets a private `TMPDIR`. Run-host sets `PYTEST_DEBUG_TEMPROOT` to the same directory. Pytest uses it as the base for its temporary files. At exit, run-host removes the temporary tree without following symlinks. If removal fails, the run keeps its exit status.

The optional `[[agent.host]] tbhbdev` key names an absolute executable path on that host. Its default is `$HOME/.local/bin/tbhbdev`, using the remote account’s home. Local `ssh` and `tmux` resolve against a fixed system PATH. Remote launch and transfer scripts add the account’s `$HOME/.local/bin` and the standard package directories on macOS, and skip login shell startup.

The coordinator stores metadata under `$XDG_STATE_HOME/tbhbdev/agent-runs/` on the coordinator. Each launch moves records of runs past their time limit into `ended.d/YYYY-MM/` in that folder, and every command still finds a run there by its name. A launch saves its own record under `launch.lock` and releases the lock before it asks a host about a possible duplicate. If it refuses the run, it deletes that record. The record says that it's pending until the host has the run's files. Meanwhile `agent status NAME` prints `phase=starting`, and only `agent clean --force NAME` removes the record and stops the launch. The other commands refuse to run. If the launcher is killed, the record expires after twice `launch_wait_seconds`, and then the name and the brief are free again. If the host already has files of that run, the next launch under the name reports a collision, and `agent clean --force NAME` removes them. The remote directory uses the same location under the run account, with `.local/state` under home as the default state directory. The transfer claims `<name>.owner` with `set -C` before extracting inputs. It refuses an existing session or any `<name>.*` file with exit status 73. A collision never kills the existing session.

The tmux socket is `-S <sockets_dir>/agents`. The driver creates the configured directory with mode 0700 and refuses a symlink, another owner, or any other mode.

`wait` prefers the final answer and returns the exit status of the run. It polls every 30 seconds. Consecutive connection failures stop after 240 seconds with exit status 75. Exit codes 1 and 75 overlap with harness exit codes. Read the first result line to distinguish an unknown or unreachable run from a harness result. Agent text follows that line.

The build pushes its branch and opens any new pull request from the harness. A build with `--start-ref` pushes to the remote branch from that option.

| Exit status | Result |
| --- | --- |
| 0 | The build meets its commit and push requirements, or the host posts the review. |
| 4 | The commit check fails. The log starts the reason line with `commit check failed:`. |
| 6 | The build didn't produce a new commit with `--expect-commit` enabled. The log starts the reason line with `no new commit:`. |
| 9 | The destination branch lacks the build commit on origin, or the host couldn't verify it. The log starts the reason line with `push failed:`. |
| 10 | The harness succeeded but the host didn't post a review. The log starts the reason line with `review not posted:`. |

The commit check compares local branch tips and detached `HEAD` with the refs recorded before the harness started, including refs fetched during preparation. It requires new history to descend from the starting commit, with an exception for the run branch in a `--start-ref` build. On an ancestry failure, it records the count and short commit IDs in the log. If the harness leaves the run branch checked out and other branches contain new commits, the check requires new history on the run branch. When a build requires a commit, run-host verifies that the destination branch on origin contains the recorded commit.

If a build harness fails, run-host keeps its exit status, log, and worktree. Committed work remains available for patch export, including work at the current checkout when the run branch has no new commit. `tbhbdev agent status NAME` shows the last recorded reason next to a nonzero return code when the log contains a reason.

Each claim writes a random run ID to the local metadata and the remote `<name>.owner` file before extracting inputs. Remote commands read the ID from the first line of stdin and compare it with `<name>.owner`. The ID stays out of SSH arguments and host audit logs. The tmux start passes run-host `--owned`, and run-host checks `<name>.owner` first. The file must be a regular file, never a symlink. Its mode must be 0600 and its owner the running user. Its content must be the ID followed by a newline. An empty ID, a missing file, a directory, a named pipe or any other content refuses the start with exit status 1 and leaves the earlier run's files untouched. Run-host writes its log and return code for a failed start only while it holds `<name>.run.lock`. A refusal before that point leaves every record unchanged. Later commands check that ID before they act. A mismatch or missing owner archives local metadata and reports `not owner`. After a transfer error, the driver retains metadata only when a remote owner check succeeds. The driver sends the raw brief and starts run-host with the configured `--host`. Every tmux call uses `-f /dev/null`, and session creation passes an absolute executable with separate arguments.

`kill` writes `<name>.stop` and closes the tmux session to notify the supervisor with SIGHUP. The supervisor ignores that signal once the harness ended, but it reads the file before it posts a review. The supervisor stops its children before it records the return code. The coordinator writes 137 only after the session closes and the grace period elapses without a return code, and only while no supervisor holds `<name>.run.lock`. A held lock means the supervisor is still publishing, so the coordinator leaves the return code to it. It also writes `<name>.rc.fallback`, which makes `clean` require `--force` because processes might still run.

The host keeps a bare mirror at `$XDG_STATE_HOME/tbhbdev/agent-mirrors/<git host>/<owner>/<repo>.git`. An empty or unset `XDG_STATE_HOME` uses `~/.local/state`. Only host git touches the mirror, under its `agent-mirror.lock`. Before launch, the supervisor makes a separate run clone at `<account clone>/.worktrees/agent-<name>`. That clone has its own `.git` directory. Inspection output from both repositories is untrusted.

```text
Don't run git inside a run clone: it is agent-written. Use `tbhbdev agent log|diff NAME`.
```

For a run with a nonzero return code, `log NAME` shows the last 65536 bytes of its host log. Otherwise, `log NAME` shows the final output or output stream for a full-access run.

When `agent/NAME` exists on origin, `diff NAME` shows changes from the merge base with the default branch to the tip of the pushed branch. For a failed build, an unpublished branch, or an unavailable origin, build inspection reads the run clone. This uses the recorded starting commit and tip when available. Older runs can resolve the starting commit from the first entry in Git's reference log for the run branch and the tip from `HEAD`.

For a finished build, `tbhbdev agent diff NAME --patch > run.mbox` exports the committed changes as a complete `mbox` file without contacting origin. Apply the series with `git am --keep-cr run.mbox`. The export skips uncommitted changes. A build with no new commits produces empty output.

Local inspection and export use a temporary bare repository that reads objects from the run clone. They read commit IDs as data and skip the run's Git configuration. They refuse symlinks along the clone path and in the Git metadata they read. The reads also fail when Git uses object alternates or a multi-pack index, or when Git can't read the object or ref directories. The symlink scan and read can race with a running harness. Both paths turn off external diff, text conversion, and color. The command caps display output at 65536 bytes and filters terminal controls. Patch export preserves the file bytes. `wait` and `status` use the run's state files. The mirror never prunes, so disk use grows with history until a pruning follow-up.

Cleanup refuses an open session. `wait` keeps the worktree after the run ends. Cleaning an owned run requires `clean --force` because cleanup can't verify publication or tell whether you read the output. Read the output and verify pushed commits before forcing cleanup. The command moves the run clone and per-run files into dated trash without reading agent-written git state. Cleanup refuses a symlink in place of the run clone. Retries skip completed moves. After cleanup removes the files, you can reuse the name. `keep` records a marker and also succeeds if the marker exists. For full-access review runs, `diff` prints the final output or output stream from the host.

Ref resolution runs outside the clone against the SSH URL from the repository argument. Remote Git uses an empty environment and explicit overrides for hooks, file monitoring, SSH, credentials, prompts, external protocols, paging, submodules, and automatic maintenance. It disables lazy fetching. Remote scripts use the C locale. Run file reads refuse symlinks, bound byte counts, check status fields, replace invalid UTF-8, and remove terminal control characters.

## Risk

The driver’s mirror receives agent-pushed objects.

Codex runs from the PATH of the account.
