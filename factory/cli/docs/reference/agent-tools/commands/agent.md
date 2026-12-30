---
description: Run coordination, host checks, fetch refs, and build run expectations.
generated:
  - role: generated
    harness: claude-code:2.1.330
    model: anthropic:claude-sonnet-5-6
    effort: high
    surface: sdk-cli
    session: sha-256-64:b987a8dbde785079
    at: "2026-12-30T02:28:07Z"
status: stable
tags: [agent-tools]
title: Agent
type: Reference
---

# Agent

`agent` requests and coordinates runs with `launch`, `run`, `send`, `wait`, `status`, `log`, `diff`, `kill`, `keep`, and `clean`.

`heal HOST...` brings each host to the latest command-line tool build on `main` without checking limits or launching a run, and prints one line per host (`HOST: before <version> after <version>` or `HOST: heal failed: <cause>`). It exits nonzero if any host fails or is unknown.

## Launch and steer

`tbhbdev agent launch` checks the brief and any `--schema` file before contacting the run host.
It refuses either input with a 1Password reference (`op://`), a private key header, or any of the token prefixes `ghp_`, `github_pat_`, `sk-ant-`, `AKIA` or `xoxb-`.
It exits nonzero and reports the input and the refusal kind without including the matched text.

For a repository run, `agent launch` reads the Actions variable `PR_SIZE_EXEMPT` of that repository with the caller's GitHub sign-in, and sets a nonempty value in the run's environment. When the read fails, the reason appears in the launch output and the launch goes on. A repository that doesn't have the variable doesn't count as a failed read.

Launch a Codex build with `agent launch --steer` to accept messages while its turn is active.
Run `agent send RUN "MESSAGE"` to steer that turn. `send` applies the same credential check as `launch` before contacting the run host.
Steering requires a build without `--schema`. If the run is unknown or its thread has no active turn, `send` returns an error.
`agent send --harness claude RUN "MESSAGE"` prints `Claude delivery is not built` and exits with status 1.

## Profiles and model selection

`--profile` accepts the rotation profiles in the table below, plus the legacy `review` and `scratch` profiles.
Default entries come from `Settings.launch_profiles` in `factory/cli`:

| Profile | Models (rotated least recently used) | Execution profile | Claude capacity sources |
| --- | --- | --- | --- |
| `build` | `claude-sonnet-5-6`, `gpt-6.2-sol`, `gemini-helium-high` | `build` | `primary`, `admin`, and `secondary` from `2026-12-24T02:01Z` |
| `build-review` | `claude-sonnet-5-6`, `gpt-6.2-sol`, `gemini-helium-high` | `review` | `primary`, `admin`, and `secondary` from `2026-12-24T02:01Z` |
| `design`, `plan` | `claude-opus-5-6`, `gpt-6.3-astra`, `gemini-4-neon-high` | `build` | `primary`, `admin`, and `secondary` from `2026-12-24T02:01Z` |
| `design-review`, `plan-review` | `claude-opus-5-6`, `gpt-6.3-astra`, `gemini-4-neon-high` | `review` | `primary`, `admin`, and `secondary` from `2026-12-24T02:01Z` |
| `triage`, `merge` | `claude-haiku-5-5`, `gpt-6-luna`, `gemini-4-hydrogen-high` | `build` | `primary`, `admin`, and `secondary` from `2026-12-24T02:01Z` |
| `security` | `claude-opus-5-6` | `build` | `primary` only |
| `security-review` | `claude-opus-5-6` | `review` | `primary` only |
| `security-build` | `claude-sonnet-5-6` | `build` | `primary` only |

The default effort is `high` for every profile.
`--model`, `--effort`, `--harness`, and `--claude-source` are optional for rotation profiles.
For non-security profiles, passing any of those flags by hand overrides the default and the local run record lists it under `overrides` alongside `launch_profile`.
Security profiles refuse `--harness`, `--model`, or `--claude-source` overrides that try to leave their pinned harness, model, or `primary` account.
The operator's ruling of 2026-12-22 keeps hardening builds on `security-build` (`claude-sonnet-5-6` on `primary`).
When the launcher selects Claude from a profile without `--reason` or manual model/source overrides, it records `profile <NAME>` as the reason.
The legacy `review` and `scratch` profiles still require `--model` and `--effort`.

Automatic exclusion of the builder's provider on `-review` profiles, fallback on refusal, `[agent.profiles.<name>]` TOML overrides, and `--wait` don't exist yet (later parts of `tbhb-dev/tbhbdev#4319`).
Until part 2 merges, callers must pick a different provider by hand with `--harness` or `--model` when reviewing a build.

Concurrent sessions share `launch-rotation.json` beside `agent-runs` under `$XDG_STATE_HOME/tbhbdev`, guarded by a sibling `launch-rotation.lock` file.
Rotation skips unconfigured Claude capacity sources. Security profiles refuse to launch when `primary` isn't configured.
Each `-review` profile uses the same checks and tools as `review`, including defaulting `--ref` to `HEAD`.
`design`, `plan`, `triage`, `merge`, `security`, and `security-build` use the same checks and tools as `build`, including write credentials and `--expect-commit` by default (pass `--no-expect-commit` when a run doesn't make a commit).

## Version and launch options

`agent launch` transfers its command-line tool bundle to the run host and checks the host's limits, admitted runs, and slots. Run `agent heal HOST...` to update a host to the latest build on `main`.

`tbhbdev agent launch --fetch-ref REF` makes `refs/heads/<branch>` available as `origin/fetched/heads/<branch>` and `refs/pull/N/head` as `origin/fetched/pull/N/head`.
Repeat `--fetch-ref` up to eight times with either profile.

`tbhbdev agent launch --worker-workflow ID` launches a review as the registered worker `worker/ID` when the caller has no tmux pane.
See [Agent configuration](../agent-configuration.md) for the `[agent.worker]` table that registers it.

Pass `--plan-model MODEL` to `agent launch` to split a Claude build into a planning run followed by a build run.
Planning uses `MODEL` in plan mode with `plansDirectory` set to the run folder and saves one Markdown plan file.
After planning exits, the build run receives the path to that plan in its brief and carries out the plan under `--model`, and the run record lists both phases with their models.

## Build publication

Build runs expect a new commit and an updated origin branch by default.
Pass `--no-expect-commit` for a research run that can finish without committing or pushing.
After a successful harness exit, `agent wait` returns 6 for a missing commit, 9 for an unchanged or unverifiable run branch on origin, and 10 if the host fails to post a review.
Use `agent status NAME` to see the reason.

For a build that updates an existing pull request, pass both `--fetch-ref refs/heads/<branch>` and `--start-ref refs/heads/<branch>`.
The run starts at the fetched commit and pushes to the existing pull request branch.
The command refuses the repository's default branch.

A build run that opens a pull request writes `.github/PULL_REQUEST_DRAFT.md` in its worktree and keeps it out of commits.
Set `base` in the draft's frontmatter to identify the target branch.
After pushing its `agent/` branch to origin, the run calls `tbhbdev pr create` from the worktree.
`pr create` checks the draft and adds the commit trailers and the opener's identity to the body.
Once GitHub opens the pull request, the command records it in the opened ledger.
CI fails a pull request whose diff contains the draft.

## Rescued work

When a build run fails, the launcher commits its uncommitted files under the subject `chore(agent): rescue the saved work of a failed run`.
It signs that commit with the agent account's signing key, then scans and pushes it.
If the run's own branch isn't on origin, the commit goes to `agent/NAME`.
Otherwise the launcher leaves that branch unchanged and pushes to `agent/NAME.rescue`.
A run with `--start-ref` always uses `agent/NAME.rescue` for uncommitted files.
The rescue branch also contains any commits the run made but didn't push.

Run `tbhbdev agent status NAME` or `tbhbdev agent log NAME` to find the result.
A log line that starts `fault publication: published rescue to` names the rescue branch and the run's branch.
`agent diff NAME` doesn't read the rescue branch, so fetch it to inspect it:

```sh
git fetch origin agent/NAME.rescue
git log --patch origin/main..FETCH_HEAD
```

To finish the work, launch a build run with `--fetch-ref refs/heads/agent/NAME.rescue` and tell it to merge or cherry-pick `origin/fetched/heads/agent/NAME.rescue`.
To update an existing pull request, also pass `--fetch-ref` and `--start-ref` for its branch.
Delete the rescue branch once another branch has the work.

A result that starts `kept local:` means the launcher pushed nothing, and the work stays in the run clone on the host that ran it.
The result ends with the clone's path.
Copy the files you need from that clone before you run `agent clean --force`.

## Rewriting the start branch

To push rewritten history, use `--force-with-lease=refs/heads/<branch>:<sha>` with the commit ID from `origin/fetched/heads/<branch>`.
Git refuses the push if the remote branch has moved since the fetch.

## Sweep

`tbhbdev agent sweep` prunes idle Bazel output bases of the invoking account under `$HOME/Library/Caches/bazel/_bazel_$USER` on macOS and `$HOME/.cache/bazel/_bazel_$USER` on Linux. The step inspects directories whose names are 32 lowercase hex characters and skips `install/`, `cache/`, `bazel-disk-cache`, and every other name. Sweep removes an unowned base when its `server/server.pid.txt` file is missing or holds a dead process ID, no running command line names the base as its output base, and the base directory is older than `[agent] bazel_base_min_age_days` days (default `2`). Any unreadable process ID file keeps the base. Each removed or kept base gets one log line with the reason, and `--dry-run` prints those actions without deleting anything.
