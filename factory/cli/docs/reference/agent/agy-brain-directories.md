---
description: How an agy run maps to its brain directory, and which brain files a reader may open.
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:5791e98cf8338ef1
    at: "2026-12-07T13:33:40Z"
status: draft
tags: [agent, agy]
title: agy brain directories
type: Reference
---

# agy brain directories

Each agy conversation keeps its files in `~/.gemini/antigravity-cli/brain/<conversation id>/`. The conversation id, a UUID, is the key from a run to that directory. This page comes from the code in this repository. The author didn't read any host's brain directory, so the transcript file names and the check across hosts are still open.

## Identifier

Read the conversation id from the first source that has it:

- `ANTIGRAVITY_CONVERSATION_ID` in the environment of a hook or tool process. It specifies the executing conversation, a subagent included.
- `conversationId` in a hook payload. The payload's `artifactDirectoryPath` is `<brain>/<conversation id>/`, so its parent is the brain root. `tbhbdev identity record antigravity` keeps that root as `brain_root` in the session record, beside `started_at` and `launch`.
- `conversation_id` in the output of `agy --output-format json`, and in the `init` event of `--output-format stream-json`.

The session record doesn't hold the raw conversation id: `save_agy_session` hashes the id with `sha256_64` and stores `brain_root`, `started_at` and `launch` instead, so a reader can't recover the UUID from it.

`agent exec` starts agy with `--print` and no output format, so a run's output and log don't contain the id today. Without a hook environment variable, a hook payload, or JSON output (`--output-format json` or `--output-format stream-json`) on the launch, no source holds the raw id, and this page doesn't change the launch.

Don't match by time. In 24 hours on the Linux run hosts, runs touched 255 brain directories and 257 agy runs ended. Runs overlap, and a subagent adds a directory of its own.

## Subagents

A subagent has its own brain directory. Its `.system_generated/messages/` folder holds an `invoke_subagent` message with `recipient` set to the child and `sender` set to the parent. The run's directories are the root conversation's and each directory whose chain of senders reaches that root, to a depth of 8. The code walks from a child up to its root, so a reader that starts from the root lists the directories and walks each one.

## File allowlist

A reader opens the files on this list, by exact name, under one conversation's directory:

- `.system_generated/messages/<name>.json`, except `read.json`. This repository doesn't read other brain files.

The transcript files aren't on the list yet. Add each one by exact name after listing a brain directory on a host. The reader skips a name that isn't on the list and doesn't match a directory by glob. As a second guard, refuse any name that contains `token`, `credential`, `secret`, `auth` or `oauth`, or that ends in `.key`, `.pem` or `.env`.

## Open checks

- Run agy three times on two hosts and confirm that a second reader reaches the same directories.
- List the transcript file names and the database tables.
