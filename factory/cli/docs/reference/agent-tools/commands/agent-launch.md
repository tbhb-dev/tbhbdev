---
description: The run state files for a bundled agent launch.
status: draft
tags: [agent-tools]
title: Agent launch
type: Design Draft
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:ca6967c298a12520
    at: "2026-11-28T11:59:37Z"
---

# Agent launch

`agent launch` isn't built yet. This run-folder contract describes what later pull requests add. For each run, the driver sends its build of `tbhbdev` to the host so the host can start the run from that build.

`NAME` is the run name. The following paths are relative to the run state folder.

- `NAME.cli.tar` holds the bundle. The host checks the `sha256` digest before it unpacks the bundle. After unpacking, it deletes the archive.
- `NAME.cli/lib/` holds the unpacked tree at the Python import root, including `requirements.txt`.
- `NAME.cli/venv/` holds the virtual environment that uv builds from the pinned requirements. A `.pth` file points at `NAME.cli/lib/` so the interpreter can import the bundle in isolated mode.
- A run started by `agent launch` finds the copy of `tbhbdev` sent with the launch at `NAME.cli/bin/tbhbdev` first on `PATH`, and its harness hooks name that build.
- `NAME.build` holds JSON with `commit`, `sha256`, and `module`. `agent run` writes it before the dispatcher starts.

After writing the result file, the host removes `NAME.cli/`.
