---
description: Peer-run brief skeletons and checks.
generated:
  - role: generated
    harness: claude-code:2.1.319
    model: anthropic:claude-sonnet-5-5
    effort: high
    surface: sdk-cli
    session: sha-256-64:e23dce32b8825437
    at: "2026-11-26T03:16:54Z"
status: stable
tags: [agent-tools]
title: Brief
type: Reference
---

# Brief

`tbhbdev brief new RUN --repo OWNER/REPO` writes a peer-run brief skeleton to stdout, or to a file with `-o FILE`.
Its first line is a template marker, `<!-- template: NAME VERSION -->`, such as `<!-- template: peer-run v1 -->`.
Fill its placeholders, then run `tbhbdev brief check FILE...` to check the brief.
The author of a completed brief runs the check, and so does the coordinator's pre-launch check on every brief before it launches a run.
Rendering a brief stays with the caller.
The check reads the template name and version from the first line and reports a missing or malformed marker.
Each problem prints as `FILE:LINE: RULE`, and a rule the brief lacks points at line 1.
The command exits 1 if any file has a problem.
`--profile PROFILE` (default `build`), `--start-branch BRANCH` and each `--fetch-ref REF` give the check the launch's profile, start branch and fetched refs, so it checks the brief as the launcher does.
Use `--branch` and `--base` to override the worktree defaults.
`--push --scan-command CMD` includes the required outgoing scan command supplied by the operator.
The command must be non-empty and contain no newline or backtick.
The check normalizes Unicode, whitespace and case before searching for forbidden instructions and removing fixed sentences in their generated sections.
It matches phrases by spelling and section placement.
Authors can add lines in Hard rules.
Use it to catch omissions and common mistakes.
Review the brief's intent separately.
