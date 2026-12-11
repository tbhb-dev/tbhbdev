---
type: Architecture Overview
title: Glossary
description: The terms snapshot, spool, source, probe, and window as agent-capacity uses them.
tags: [architecture, go, agent-capacity]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# 12. Glossary

| Term | Meaning |
| --- | --- |
| Window | A plan usage period of one vendor account, such as `5h` or `7d`, with a used fraction and a reset time. |
| Snapshot | One JSON file in the spool for a vendor and account alias, with the capture time and the vendor's data. |
| Spool | The folder that holds the snapshots, set by `--spool-dir`. |
| Source | An adapter that reads one kind of input and returns windows, such as the Claude status line or the Codex rollout files. |
| Probe | A command that runs a vendor tool and stores the quota data it reports in the spool. |
| Freshness | How a reading is aged: `fresh`, `carried`, or `reset`. |
| Component | A package or entry point that `.go-arch-lint.yml` names and gives an explicit list of allowed imports. |
