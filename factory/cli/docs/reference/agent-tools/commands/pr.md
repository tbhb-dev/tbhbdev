---
description: Checking, creating, editing, readying, rerunning, closing and rebasing pull requests, and reading their checks.
generated:
  - role: generated
    harness: claude-code:2.1.330
    model: anthropic:claude-opus-5-6
    effort: high
    surface: sdk-cli
    session: sha-256-64:0c2c05b30fa7e5bb
    at: "2026-12-30T00:33:01Z"
status: stable
tags: [agent-tools]
title: Pull request commands
type: Reference
---

# Pull request commands

`pr check [DRAFT]` checks a draft, and `pr create [DRAFT] [--dry-run] [--issue OWNER/REPO#N]` opens a pull request from it.
Both default to `.github/PULL_REQUEST_DRAFT.md`.

`pr create --issue OWNER/REPO#N` adds an `Issue: OWNER/REPO#N` trailer to the body, linking the pull request on the issue's timeline. When `--issue` is omitted, `pr create` reads `TBHBDEV_ISSUE` for the same reference. `--dry-run` prints the command and rendered body.

`pr create` turns on GitHub's auto-merge for a pull request it opens that isn't a draft. GitHub refuses auto-merge on a draft, so `pr ready` turns it on after marking the draft ready. GitHub then merges the pull request, or adds it to the merge queue, once the branch's ruleset is met. If GitHub refuses `pr create`, it warns and the pull request stays open.

`pr check` and `pr create` report the draft line when a GitHub closing keyword such as `Fixes` precedes an issue reference. The factory closes issues after its closure checks.

`pr edit DRAFT --pr N [--issue OWNER/REPO#N]` updates pull request N and requires the draft path.
It reads the LLM trailers from the pull request's commits on GitHub and refuses the edit if it cannot list those commits.
`pr edit --issue OWNER/REPO#N` places one `Issue: OWNER/REPO#N` line in its own paragraph before the final trailer paragraph, replacing any existing unfenced `Issue:` trailer line in the draft or on the pull request, and refuses an invalid reference before reading the draft or calling GitHub.
When `--issue` is omitted, `pr edit` preserves a valid unfenced `Issue:` line already on the pull request and ignores `TBHBDEV_ISSUE`.
`pr ready N [N...]` marks each one ready for review, only when the pull request's GitHub author is the account the agent's own `gh` runs as, and then turns auto-merge on.
GitHub refuses auto-merge for a pull request that could merge at once. When the base branch has a merge queue and the merge state is `CLEAN` or `HAS_HOOKS`, `pr ready` puts the pull request into the queue at the head it read, with the same `gh pr merge` arguments as `merge`. It waits briefly while the merge state reads `UNKNOWN`. It never merges directly or goes around the ruleset. Without a merge queue it only warns.
A second run succeeds when auto-merge is on or the pull request is in the queue. It's also the way to finish a pull request that somebody marked ready on GitHub's website.
If GitHub refuses auto-merge and `pr ready` can't queue the pull request or rule out a merge queue, it prints the number and the reasons, goes on to the later numbers, and exits 1. A pull request that it can't mark ready stops the command.
`pr retitle N TITLE` changes only the title of pull request N, leaving its body and labels as they were.
It applies the title rules of `pr create` (a Conventional Commit header of at most 64 characters, and the secret scan).
`pr rerun N` reads every page of runs for pull request N's current head commit and reruns the failed jobs of every failed run.
Passing and unfinished runs are skipped.
It reports an error when no failed run exists.
It attempts every rerun even if one fails, and returns the first failure's exit code.
`pr close N --reason TEXT [--worker-workflow ID]` checks the caller's identity, the open state, and the opened ledger before closing the pull request in origin's repository.
To close from a scheduled workflow, register the launcher executable under `[agent.worker] path` on the machine that runs it and pass `--worker-workflow ID`.
The close comment ends with `Closed-by: worker/ID` for the registered worker or `Generated-by` for an agent session.
`pr delete-branch N` deletes only the head branch of a closed or merged pull request in origin's GitHub repository.
It refuses fork heads, `main`, protected branches, and unreadable metadata.
`pr delete-orphan-branch BRANCH --expect SHA` deletes an origin branch that has no pull request.
It runs only from a managed run (one with `TBHBDEV_RUN_NAME` set) or by the operator, and the pre-push guard refuses the delete from any other agent session.
It refuses `main`, invalid names, protected branches, a branch whose tip isn't `SHA`, a branch with an open or merged pull request, and unreadable branch or pull request metadata.

`tbhbdev pr rebase N [N...]` asks Renovate to rebase open pull requests in the repository named by `origin`.
It ticks the rebase checkbox only for pull requests from the Renovate bot and preserves the rest of each body.
It skips checked boxes and stops at the first failure.

`tbhbdev pr update-branch N` merges the base branch into the head branch of any pull request through the GitHub API, and prints gh's result.
Unlike `pr rebase`, it isn't limited to Renovate pull requests.

`tbhbdev pr check` and `pr create` count lines added by `HEAD` after linting the draft. They run a bundled copy of the rules size counter through Bash and `scc` 4.1.0, without starting Bazel. The commands refresh the required remote-tracking refs on `origin` together and use local refs during a dry run. When `origin` is a local mirror with a push URL on GitHub, they fetch from GitHub first and use the mirror if that fails. They never move the default branch's ref back to an older commit. They report added code and raw line counts against limits of 400 code lines and 1,500 raw lines. If either count exceeds its limit, the check fails with a message to split the change into stacked pull requests. When both counts exceed their limits, the problem reports the code count. If the counter is unavailable or returns an error or invalid JSON, the check fails with `size count unavailable: <reason>`, and `pr create` refuses to open the pull request.

The counter compares `HEAD` with the merge base of `HEAD` and the draft's base branch. For a draft based on a different branch from the default, the counter finds each branch's merge base with `HEAD` and merges those two commits. It compares the resulting tree with `HEAD`. If the merge conflicts, the counter uses the common ancestor of `HEAD` and the default branch. If `origin`'s default branch is unknown, the counter uses the draft's explicit base alone.

Install `scc` with `mise install` or use the Bazel tool shims. The counter uses the same exemptions as CI for lockfiles, generated files, vendor files, test data, snapshots, and prose. Configuration languages count only toward the raw limit. A repository exempts its own paths with `-pr-size` in `.gitattributes`, and the counter reads that file from the base branch. `PR_SIZE_EXEMPT` exempts more paths with patterns such as `api/**:docs/**`, from the environment or, over the limit and outside a dry run, from the repository's Actions variable, and `pr-size` in `.gitattributes` overrules it.

`tbhbdev pr checks N` reads pull request N in the current repository.
It reads checks from the head commit by its hash, including all pages of check runs and commit statuses.
It prints the head commit hash on the first line, then one `SHA name: CONCLUSION` line per check.
Unfinished checks (`PENDING`, `QUEUED`, `IN_PROGRESS`, `WAITING`, `REQUESTED` or a pending commit status) print `PENDING`.
Exit code 0 means every check is green: `SUCCESS`, `NEUTRAL` or `SKIPPED`.
Exit code 1 means a failed check or any value the command doesn't know (including lowercase ones, a commit status of `EXPECTED`, or a completed check with no conclusion).
Exit code 3 means the head has no checks yet, or nothing failed but a check is still unfinished.
A check run that hasn't completed reads its status and never its conclusion.
A commit status is green only for `SUCCESS`.
A missing pull request, a failed read or a check with no name exits nonzero with an error.
