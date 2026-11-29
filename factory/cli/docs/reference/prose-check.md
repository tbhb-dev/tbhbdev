---
description: Vale, cspell and rumdl check of prose before it is posted.
generated:
  - role: generated
    harness: claude-code:2.1.330
    model: anthropic:claude-sonnet-5-5
    effort: high
    surface: sdk-cli
    session: sha-256-64:3ec47fd6776a937b
    at: "2026-11-29T02:37:33Z"
status: stable
tags: [prose]
title: Prose check
type: Reference
---

# Prose check

`tbhbdev.prose_check` checks Markdown prose before a tool posts it. It's a thin public wrapper over the lint that `tbhbdev alpha pr check` runs, so one path decides what prose may be posted.

```python
check_prose(text: str, what: str, *, root: Path) -> None
```

- `text` is the Markdown to check and `what` names it in the refusal message.
- `root` is the repository root, which holds `.vale.ini`, `.vale/` (the project style, the shared `tbhbdev` style and vocabulary, and the synced packages), `.cspell.jsonc`, `.cspell-words.txt` and `.rumdl.toml`.

The function calls `tbhbdev.pull_request.prose.lint` with `root` as the working directory, because `lint` finds the repository root from there. It lints the text as `.github/PULL_REQUEST_DRAFT.md`, the uncommitted worktree draft path that `pr check` uses, so the globs in the three configs match and a vale style missing from `.vale/` is synced first. The working directory is restored afterwards.

It returns `None` when the text is clean. Otherwise it raises `ProseRefused`, a `RuntimeError`, with a message of `what` followed by one `line N: <rule text>` line for each finding, where the rule text is the linter's own message. A missing lint config raises it too, and so does a linter that can't run, such as a missing or non-executable one, with a message naming `what` and the OS reason. `tbhbdev alpha pr check` keeps calling `lint` directly.
