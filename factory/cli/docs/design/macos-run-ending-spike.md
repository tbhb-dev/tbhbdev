---
type: Design Draft
title: macOS run ending spike
description: The protocol that tests how a macOS run ends every process it started inside the sandbox, and the status of its results.
tags: [design, spike, sandbox, macos]
status: draft
generated:
  - role: generated
    harness: claude-code
    model: anthropic:claude-sonnet-5-5
    at: "2026-12-11T00:00:00Z"
---

# macOS run ending spike

## Summary

The spike asks which method ends every process a run started inside `srt` on a macOS peer, including detached and environment-clearing processes. It has not run. The author's host was Linux, where neither `sandbox_check` nor the macOS responsible-process mechanism exists, so this document holds the protocol and no results.

## Status

| Candidate | Result |
| --- | --- |
| Responsible process | Not run |
| `sandbox_check` against the run's canary path | Not run |
| One run at a time, with leftover agent-account processes ended | Not run |

No candidate is recommended. The marker sweep on `TBHBDEV_RUN` is known to miss `/bin/sleep` and `env -i` children, and a wrapper killed with `srt` ends nothing.

## Cases

Run each candidate against each case on a macOS peer, inside one `srt` run, then end the run and list what survives.

1. A detached sleep: `setsid`-style detach, or `nohup /bin/sleep 600 &` followed by the shell exiting.
2. An `env -i` child: `env -i /bin/sleep 600 &`, which carries no `TBHBDEV_RUN` marker.
3. A Bazel server: `bazel info` run inside the sandbox, which leaves a server behind.
4. Two runs at once: the method ends only the processes of the run it was asked to end.
5. A killed wrapper: send `SIGKILL` to the wrapper, then apply the method from a separate process.

## Evidence to record

- The macOS version and `srt` version.
- For each case and candidate, the process list before ending, the command that ended the run, and the process list after, as raw output.
- For the responsible-process candidate, the process-to-responsible-process relation for each case.
- For the `sandbox_check` candidate, the check's result for each surviving process against the run's own `temp/` and `proof/` paths.
- The cost of the winning candidate: the added code, its run time per run, and any permission it needs.

## Pass rule

A candidate passes when no process from either run's cases survives for the run it ended, and the other run's processes all survive. Report the cheapest passing candidate and its cost. If none passes, report the fallback and what it gives up.
