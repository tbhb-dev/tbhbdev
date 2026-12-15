---
type: Architecture Overview
title: Glossary
description: The terms quota snapshot, spool, quota source, quota probe, and quota window as agent-capacity uses them.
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
| Quota window | A plan usage period of one vendor account, such as `5h` or `7d`. It has a used fraction and a reset time. |
| Quota snapshot | One JSON file in the spool for a vendor and account alias, with the capture time and the vendor's data. |
| Spool | The folder of quota snapshots, set by `--spool-dir`. |
| Quota source | An adapter that reads one kind of input and returns quota windows, such as the Claude status line or the Codex rollout files. |
| Quota probe | A command that runs a vendor tool and stores the quota data it reports in the spool. |
| Freshness | The state of a reading: `fresh`, `carried`, or `reset`. |
| Architecture component | A package or entry point that `.go-arch-lint.yml` names and gives an explicit list of allowed imports. |
