---
description: Fail-closed gitleaks scan of text before it is posted.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:5791e98cf8338ef1
    at: "2026-12-07T13:33:40Z"
status: stable
tags: [secrets]
title: Gitleaks check
type: Reference
---

# Gitleaks check

`tbhbdev.gitleaks_check` scans text for secrets before a tool posts it. It's a thin public wrapper over the [secret scan](agent/secret-scan.md) of `tbhbdev pr` and `tbhbdev merge`, which describes the private config, the canary rule and the visibility rules.

```python
scan_text(text: str, what: str, *, root: Path, gitleaks: str, visibility: str) -> None
```

- `text` is the text to scan and `what` names it in the refusal message.
- `root` is the repository root, which holds `.gitleaks.toml`.
- `gitleaks` is the gitleaks executable.
- `visibility` is the GitHub visibility of the repository the text goes to. Only `PRIVATE` skips the private config's name rules. Any other value, an empty one included, scans under the full private config.

The function returns `None` when the text is clean. It fails closed: it raises `ScanRefused`, a `RuntimeError`, on a missing or unreadable private config, one without the `tbhb-private-canary` rule, a gitleaks failure, a missing or non-executable scanner and any finding. The message names rule IDs and line numbers, or for a scanner that can't run the executable and the OS reason, never matched text. A root without a `.gitleaks.toml` is scanned with the private config and gitleaks' defaults, and the scan prints a fixed line to stderr. The wrapper calls `tbhbdev.guard.secret_scan.scan` and turns its `SystemExit` into `ScanRefused` with the same message, and an `OSError` from running the scanner into `ScanRefused`. `tbhbdev pr` and `tbhbdev merge` keep calling the scan directly.
