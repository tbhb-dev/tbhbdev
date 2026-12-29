---
description: Review drafts, threads, policy checks and the run host's review posting.
generated:
  - role: generated
    harness: claude-code:claude
    model: anthropic:claude-opus-5-6
    effort: high
    surface: sdk-cli
    session: sha-256-64:bf54d0d6992d3a33
    at: "2026-12-29T20:50:47Z"
status: stable
tags: [agent-tools]
title: Review commands
type: Reference
---

# Review commands

`review draft N` and `review check N` create and check a review draft. The posted Summary gives the reasons for the review in one or two sentences and at most 40 words. The review event records the verdict. `review post N [--author LOGIN]` submits an approval or a request for changes and adds a `Generated-by` trailer from the posting session. `review dismiss N REVIEW_ID --reason TEXT` marks a comment review as superseded, and `review reply N REVIEW_ID --text TEXT` comments on the pull request. See [Review drafts](../review-drafts.md) for the formats and checks.

`review threads N [--unresolved]` lists thread IDs, file paths and lines, resolution states, and the first comment's author and first line.
`review resolve N THREAD` and `review unresolve N THREAD` change one thread by its `PRRT_` ID or a review comment's database ID.
They use the current clone's origin and the same GitHub account as `review reply`.

`review policy check [PATH] [--json]` checks the review files of the worktree at PATH, which defaults to the current directory.
It reads the files as data and applies none of them.
A missing file passes, because the floor and its defaults apply.
It checks `.github/pull_request_review.toml` against a closed schema (`config-toml`, `config-schema`).
It checks that the template keeps the floor's required sections in order and gives each section a guidance comment (`template-floor-section`, `template-guidance`).
It checks that the draft schema is valid JSON Schema 2020-12 and sets `additionalProperties` to false (`draft-schema-invalid`, `draft-schema-open`).
It checks that checklist item ids are unique and outside `R1` to `R99`, and that escalation ids are unique and don't start with `FE` (`checklist-frontmatter`, `checklist-item-id`, `checklist-escalate-id`).
An unreadable file is `unreadable`.
The checklist's other frontmatter keys aren't validated yet.
Output is one `PATH: RULE: MESSAGE` line per finding, or with `--json` an object `{"ok": bool, "findings": [{"path", "id", "message"}]}`.
Exit 0 means no findings, 1 means findings, and 2 means PATH isn't a directory or the floor fails to load.
With `--json`, exit 2 still prints one object, `{"ok": false, "error": KIND, "message": TEXT}`, where KIND is `not-a-directory` or `floor-load`.

The run host calls `agent/review_post.py` before finishing a review run whose harness stopped with exit status 0. The host skips posting if the run name already has a `review` record, and refuses if the run already sent a review or was stopped. See [Review drafts](../review-drafts.md#review-prompts-and-checklists).

The host selects a draft for one pull request under `.git/tbhbdev-state/`. It checks the body with the packaged `CUE` schema using the `cue` version pinned in `mise.toml`. Prose linting runs in the local review commands. The host requires `commit_id` or `head_sha` to match the pinned commit, and a schema 2 draft must also name the run's repository. It requests the posting token only after these checks, the secret scan and the comparison with the verdict line.

The host posts `APPROVE`, `REQUEST_CHANGES`, or `COMMENT` against the pinned commit. Right before it sends an approval, it reads the pull request and refuses unless it's open at the pinned commit. The head can still move between that read and the request, because GitHub offers no condition for it. P0 and P1 findings require `REQUEST_CHANGES`. For headless runs without an output schema, the host reads the final verdict line separately. Any 2xx response counts as posted.

The review ends with the host's `Generated-by: LLM` trailer, which includes the run's `variant` when supplied. Antigravity reviews accept `--effort auto`, and the trailer uses the effort from a known model name. The review gate reads the commit from GitHub's `commit_id` and the provider from the trailer.

For a review in afakt, `agent/afakt_answer.py` reads the draft from the run's output instead of a draft file. [Form of the answer](../review-drafts.md#answer-of-a-review-in-afakt) The host refuses the review if the run's provider wrote part of the change, or if the provider of a commit or of the run is unknown. Before an approval it also compares the merge base on GitHub with the one that the agent reviewed. The trailer has no session and no harness version, and ends with `launch=` and the ID of the launch in afakt. The run host takes this path for a host with the [`[agent.host.afakt]` table](../agent-configuration.md#host-for-runs-in-afakt).
