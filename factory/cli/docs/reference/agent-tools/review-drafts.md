---
description: Drafting, checking, posting, and responding to pull request reviews.
generated:
  - role: generated
    harness: claude-code:2.1.330
    model: anthropic:claude-opus-5-6
    effort: high
    surface: sdk-cli
    session: sha-256-64:83d70aa0131155b7
    at: "2026-12-29T18:12:56Z"
status: stable
tags: [agent-tools]
title: Review drafts
type: Reference
---

# Review drafts

`tbhbdev review draft N` reads the PR's head through `gh` and writes a skeleton to `$(git rev-parse --git-dir)/tbhbdev-state/review-N.md`. It prints the path and keeps an existing draft unchanged. `--force` refreshes only `commit_id`. It keeps the body and the other metadata. Each worktree and PR has its own file.

Set `event` to `APPROVE` for `GO` or `REQUEST_CHANGES` for `BLOCK`. The draft also accepts `COMMENT`. The required frontmatter holds `pr`, which must match N, and the full commit hash in `commit_id`. For a run, use its pinned commit. Fill in the body and remove the guidance comments and any empty optional sections. [Review body format and example](../content.md#review-validation)

`tbhbdev review check N` checks frontmatter, validates the Markdown body in `CUE`, and scans the review body for secrets under the posting policy. By default it also runs the repository's Markdown, spelling, and prose checks. `--no-lint` skips only the local prose checks. Both posting paths validate with `CUE`. The local `review post` command also runs the repository's Vale configuration and refuses error-level alerts other than `Vale.Spelling` and `Vale.Terms`.

Replace a legacy Verdict heading with a Summary of the reasons for the review. Keep the final verdict line in the run's final message.

## Post a review document

Create `review-N.doc.md` next to `review-N.md`. Put the schema 2 metadata in YAML frontmatter and follow it with the same Markdown sections as a run draft. [Schema 2 metadata](../content.md#review-validation)

`review check N`, `review post N`, and the run host read `review-N.doc.md` when that file exists and `review-N.md` otherwise. For a schema 2 document, posting maps `GO` to `APPROVE` and `NO-GO` to `REQUEST_CHANGES`. The command returns `exists` for an active review with the same decision, run, head, and pull request by the current account or the supplied `--author LOGIN`.

Posting `review-N.md` uses its `APPROVE` or `REQUEST_CHANGES` event. The schema 2 repository must match the origin remote, and the commit must match the current pull request head. The command sends the review through the GitHub account of a recognized agent session and adds its `Generated-by` trailer. It prints `posted` or `exists` with the review ID when available. Both statuses exit 0. Refusals exit 1 and usage errors exit 2.

For an inline finding, cite the changed line as `path:line` in the draft. Posting moves it to an inline comment when the line is in the diff. The body keeps whole-PR findings and marks citations when the comparison lacks the cited line. When findings move, the body gives their count by priority and kind and their range. Body findings start at F1, and inline comments continue the sequence. Read the review and run `tbhbdev review threads N` for its inline findings.

## Answer of a review in afakt

A review over SSH leaves its draft file in the checkout. A review in afakt has no such file, and the host ignores one that it finds. The agent's answer holds the draft between the lines `<review-draft>` and `</review-draft>`, in the format of `review-N.md`. After the block come only empty lines and the last line, `VERDICT: GO|BLOCK|NO-GO` with the full reviewed head. The draft can have up to 64 KiB.

`GO` needs the event `APPROVE`, and `BLOCK` or `NO-GO` needs `REQUEST_CHANGES`. The host refuses `COMMENT` here. The run host can check and post such an answer, but no launch uses this path yet.

## Supersede or reply to a review

`tbhbdev review dismiss N REVIEW_ID --reason TEXT` prefixes the marked comment review's body with `SUPERSEDED:` and the reason. Write the reason on one line in up to 200 characters and omit review and reply markers. A review already superseded or dismissed succeeds without another edit.

`tbhbdev review reply N REVIEW_ID --text TEXT` writes a comment on the pull request with the review ID and the first eight characters of the reviewed commit hash. Omit review and reply markers from the text. On success, the command appends its own marker and prints the new comment ID.

## Review prompts and checklists

The schema 2 prompt renderer uses four templates. Tier 1 uses `tier-1.txt` for the standard review. Tier 2 uses `tier-2-a.txt` to start with the implementation and `tier-2-b.txt` to start with the tests and claimed behavior. Both tier 2 variants read the whole change, require the security lens, and apply the floor's FE escalation rules.

For a re-review, `delta.txt` supplies the previously reviewed head as Base-reviewed. The reviewer judges changes between that head and the new head, records what changed, and keeps unresolved findings by reference. The renderer can also return the schema 2 draft skeleton on its own.

A review run ends its final message with a `VERDICT: GO`, `VERDICT: BLOCK` or `VERDICT: NO-GO` line for the coordinator. Include the full reviewed head after the verdict. The host refuses to post a draft whose event contradicts that line: `GO` needs `APPROVE` or `COMMENT`, and `BLOCK` or `NO-GO` needs `REQUEST_CHANGES`. The host appends a `Generated-by: LLM` trailer and sets the GitHub review's `commit_id`.

A run sends at most one review. Right before the request, the host creates `<name>.review.sent` in the run directory and refuses if that file exists or if `agent kill` wrote `<name>.stop`. When `agent kill` finds the marker, it prints that the review may already be posted. If the request fails or GitHub's answer gets lost, the host doesn't send the review again, so look at the pull request before you start another review.

Every prompt includes the correctness (C), security (S), tests and coverage (T), docs (D), and scope (P) checklists. Each question has a stable numbered ID such as C1 or S1. The review floor retains its R and FE IDs.
