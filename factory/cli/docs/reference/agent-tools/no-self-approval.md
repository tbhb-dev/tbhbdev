---
description: Pull request authorship, approval guards, and closing commands.
status: stable
tags: [agent-tools]
title: No self-approval
type: Reference
---

# No self-approval

A session can't approve a pull request that it, or one of its subagents, opened. The rule compares root session hashes, the `session=` value in the trailers, which a subagent shares with its root.

- `tbhbdev pr create` writes `Opened-by: LLM …` as the first line of the body's trailer paragraph. It holds the opener's root identity, with no `subagent=`. `pr edit` copies the line from the live body unchanged, and likewise an ``Issue note `path` `` line of its own that a bot draft carries, `pr check` rejects a draft that contains one, and `tbhbdev merge` drops it from the commit message. When the tool can't find an agent's root, as for an Antigravity child with no brain directory, it doesn't write the line. It also skips the line and the ledger entry, with a warning, when the root's value fails the trailer check, such as one without `model=`. The merge refuses a body with an `Opened-by` line anywhere outside the final trailer paragraph, fenced code included.
- Once `gh` opens the pull request, `pr create` adds `owner/repo#N` to the opener's ledger, `opened/<root hex>.json` in `$XDG_STATE_HOME/tbhbdev/tbhbdev-state`, which defaults to `~/.local/state/tbhbdev/tbhbdev-state`.
- `guard-gh-pr` blocks `gh pr review N --approve` and a `gh api` POST to `repos/O/R/pulls/N/reviews` with `event=APPROVE` for every session. Review runs post the approving review through the run host when the verdict is GO and the pull request head matches the pinned commit.
- `tbhbdev pr close N --reason TEXT [--delete-branch] [--dry-run]` closes an open pull request, and `tbhbdev issue close N --reason completed|not-planned [--comment TEXT] [--dry-run]` closes an open issue. A blank `--reason` or `--comment` is a usage error. Both act through the agent's own `gh` and leave a final comment with the reason and the closer's identity. An agent session writes its `Generated-by` trailer. Outside a session, both commands require `--worker-workflow ID` and an ancestor process that runs the executable registered in the `[agent.worker]` table. The worker's comment ends with `Closed-by: worker/ID`. `pr close` refuses a pull request with no `Opened-by` line unless its GitHub author is the account the agent's `gh` runs as or a bot account such as Renovate's, and then its comment records that basis. It notes in its comment when the closer isn't the opener. With `--delete-branch`, it then deletes the head branch, unless the branch is on a fork, which it leaves alone and says so. Before it comments or closes, `--delete-branch` lists the open pull requests that target the head branch and refuses, naming them, when any exist or when `gh` can't list them. That policy is provisional until the review proposal settles open question 11.
- `tbhbdev pr ready N [N...]` marks each pull request ready for review through `gh pr ready`, then turns on auto-merge or puts it into the merge queue, where the base branch's ruleset still decides when it merges ([pull request commands](commands/pr.md)). It refuses unless the pull request's GitHub author is the account the agent's own `gh` runs as. It doesn't read a draft.

The guard applies only to commands the hook scans.
