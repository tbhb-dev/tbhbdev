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

The spike compares methods for ending every process a run started inside `srt` on a macOS peer, including detached and environment-clearing processes. It hasn't run. The author's host was Linux, which has neither `sandbox_check` nor the macOS responsible-process mechanism. This document gives the protocol and no results.

## Status

| Candidate | Result |
| --- | --- |
| Responsible process | Not run |
| `sandbox_check` against the run's canary path | Not run |
| One run at a time, with leftover agent-account processes ended | Not run |

No candidate has a recommendation. The `TBHBDEV_RUN` marker sweep misses `/bin/sleep` and `env -i` children, and killing the wrapper ends nothing inside `srt`.

## Cases

Run each candidate against every case on a macOS peer, inside one `srt` run. End the run. List what still runs. Cases 1 and 2 start processes that the marker sweep misses, so a candidate that repeats the sweep fails them.

1. A detached sleep, started with `nohup /bin/sleep 600 &` before the shell exits.
2. An `env -i` child, started with `env -i /bin/sleep 600 &`, which has no `TBHBDEV_RUN` marker.
3. A Bazel server, left behind by `bazel info` run inside the sandbox.
4. Concurrent runs, where ending one must leave the other's processes running.
5. A wrapper killed with `SIGKILL`, followed by the method applied from a separate process.

## Evidence to record

- The macOS version and the `srt` version.
- For each case and candidate, the raw output of the process list before ending. Add the command that ended the run and the process list afterward.
- For the responsible-process candidate: each process's responsible process in every case.
- For the `sandbox_check` candidate: the check result for each surviving process against the run's own `temp/` and `proof/` paths.
- For the winning candidate, the code it adds and its run time per run. Note any permission it needs.

## Pass rule

A candidate passes when it leaves none of the ended run's processes running and ends none of the other run's. Report the cheapest passing candidate with its cost. If none passes, report the fallback and what it gives up.
