---
type: Design Appendix
title: Command vocabulary
description: Use one list of nouns, one list of verbs and one cached tree check.
tags: [cli, go, design]
status: draft
parent: README.md
generated:
  - role: generated
    harness: codex:0.171.0
    model: openai:gpt-6.2-sol
    effort: high
    surface: exec
    session: sha-256-64:5791e98cf8338ef1
    at: "2026-12-07T13:33:40Z"
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Command vocabulary

[Design overview](README.md)

<!-- cspell:words sendmessage -->

Use `<noun> <verb>` or `<noun> <noun> <verb>`. Use the noun for the object. A nested noun narrows it, as in `review thread list`. The [mapping](S-command-tree.md) covers existing entry points. The bootstrap adds `version view`, `config show [KEY]`, `config check` and `repo view`. Root help and version flags are shortcuts. Keep Cobra's built-in help and completion machinery from introducing unregistered public leaves.

## Nouns

`admin`, `adr`, `agent`, `agent-model`, `analytics`, `app`, `archive`, `bazel`, `branch`, `brief`, `build`, `bundle`, `check`, `claim`, `cli`, `config`, `contract`, `cooldown`, `cue`, `diff`, `document`, `draft`, `escalation`, `field`, `gh`, `gh-config-dir`, `gh-poll`, `gh-pr`, `guard`, `harness`, `hook`, `host`, `id`, `identity`, `import`, `issue`, `log`, `loop`, `message`, `monorepo`, `op`, `path`, `policy`, `pr`, `pre-push`, `queue`, `range`, `record`, `relation`, `repo`, `request`, `result`, `review`, `run`, `run-stop`, `scope`, `script`, `secret`, `sendmessage-clock`, `session`, `session-context`, `session-start`, `slot`, `ssh`, `state`, `stop`, `summary`, `thread`, `title`, `token`, `tool-call`, `trailer`, `version`, `workflow`, `worktree`.

Product names, established abbreviations and fixed hook subjects are literal entries. Add a noun in the same PR as its first caller.

## Verbs

| Verb | Meaning | Verb | Meaning |
| --- | --- | --- | --- |
| add | Include a member | check | Check against stated rules |
| clean | Remove temporary state for a run | close | End an open item |
| comment | Append a work note | configure | Apply repository settings |
| consume | Take a pending claim | count | Return a total |
| create | Make a new record | delete | Destroy the object from the arguments |
| dismiss | Dismiss a posted review | edit | Change fields or relationships |
| export | Write a portable representation | fetch | Retrieve a remote copy |
| import | Bring mapped files into a repository | improve | Apply the loop improvement procedure |
| install | Put a verified tool or hooks in place | keep | Keep a run's files |
| launch | Start a bundled agent invocation | list | List records |
| map | Produce the source-to-destination path map | mark-ready | Mark a draft PR ready |
| merge | Integrate an accepted change | migrate | Apply versioned changes |
| move | Move an item or section | post | Publish a review draft |
| read | Return raw field bytes | rebase | Replay changes on the base |
| record | Capture a session | remove | Take a member out of a queue |
| reopen | Open a closed item or resolved thread | repair | Restore the expected state |
| reply | Respond to a review | rerun | Repeat a previous check or run |
| resolve | Close a review thread | run | Execute the operation from the arguments |
| send | Deliver a message | serve | Accept a transport request |
| show | Explain effective config with sources | stamp | Write attribution |
| stop | Stop an active run | sweep | Find and clean eligible items |
| triage | Classify a failure | view | Display one record or projection |
| wait | Wait for completion | | |

## Cached test for the Cobra command tree

Build the real root with inert providers. Skip Cobra's built-in `help` and `completion` subtrees by name. Walk all other registered children, including hidden commands and aliases. Assert two or three words per runnable path. Check groups against the noun list and leaves against the verb list. Match each canonical leaf to one operation in the reviewed map. Fail on duplicate operation IDs or a missing or extra release path. Reject runnable groups and collisions between aliases and leaves. Check that the two root flags identify the same build and every experimental leaf shows its stability in help and warns on use. Mark future ports as planned in the inventory so the bootstrap test requires only released leaves. Test the checker against an extra level, plural group, unknown verb, and two paths for one operation. Bazel declares the vocabulary, expected operations, and command packages as inputs. The cached check runs without IO or a clock. [Epic](H-bootstrap-epic.md)
