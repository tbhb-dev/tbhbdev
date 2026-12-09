---
type: Design Appendix
title: Adapters for GitHub and Git
description: Keep SDK types and required executable fallbacks inside adapters.
tags: [cli, go, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Adapters for GitHub and Git

[Design overview](README.md)

<!-- cspell:words githubv shurcoo stdlib -->

## GitHub

In `internal/domain/repo` declare only `Reader.Repository(ctx, owner, name) (Summary, error)`. The composition root supplies `internal/adapters/github` backed by `google/go-github`. Use `Repositories.Get` and project the result to required fields, checking for absent fields before conversion. Bound credential lookup, reservation, and HTTP with one effective deadline. Keep GitHub SDK structs and HTTP errors inside the adapter. Return typed authorization, missing/inaccessible, rate, timeout, or decode errors. [Exit mapping](C-output-and-errors.md)

For this read send one authenticated GET with no body to `/repos/{owner}/{name}` at the fixed public API origin. Scope a transport to that method and destination, turn off redirects, proxy overrides and retries, and redact tokens and response bodies. Use an explicit bundled public CA pool for this client, matching Python's `certifi` policy. A fallback installed only when the system pool is missing would still trust host-added certificate authorities on most machines. Issue 16 embeds `certifi/cacert.pem` from the pinned Python wheel, parses it into a fresh `x509.NewCertPool()` and tests private-CA refusal. The `certifi` dependency update regenerates and diffs the embedded `PEM`. The [test-only composition root](L-testing.md) can inject its own `TLS` pool. See `factory/cli/src/tbhbdev/read/github.py` and `factory/cli/src/tbhbdev/github_tls.py` at `ec917d3c48cf`.

Prefer a REST operation for each future port. Add `shurcooL/githubv4` inside the same adapter only when the specific required operation has no matching REST endpoint. Record the missing operation, token scope, and response fixture in that port. Projects v2 field updates and issue relation reads need separate checks. Confirm each operation needs GraphQL even if a query already exists. Keep session-read, scoped App-write, and automation identities separate. Budget and allow a GraphQL POST separately from the GET-only reader. Evidence at `ec917d3c48cf` includes `factory/cli/src/tbhbdev/content/issue/journal.py`, `content/issue/read.py` and `admin/request.py` in that tree.

## Quota during the parallel track

1. Walk PATH in order using the `real_gh` rule. Skip non-executables and candidates with the installed shim marker in the first 512 bytes. Call the resolved binary's `auth token --hostname github.com` with the session's `GH_CONFIG_DIR`. Capture output privately. No token means exit 4 before reservation.
2. Resolve the installed Python launcher to its verified build once. Add a top-level command that reports capabilities without writing state, `tbhbdev quota-protocol`, returning exactly `1`. Probe that same executable before invoking `gh-shim --reserve-only`. An older launcher rejects the new top-level name. Return a plain upgrade diagnostic before touching quota or HTTP. Sending the reservation flag to an old shim would spend a slot and forward an unknown flag to `gh`.
3. Resolve the requested `gh_budget.hourly_limit` and `gh_budget.core_floor` once in the Go Factory with [normal config precedence](D-config-sources.md). `config show` reports those snapshot values and their origins. Pass the two resolved integers and their origins as JSON on stdin to the probed reserve-only helper.
4. Reuse Python's session detection. In an agent session, resolve the operator quota from the same `userconfig.path()` source and per-key defaults as the ordinary Python shim, including when Go uses `--no-user-config` or `TBHBDEV_CONFIG`. Read both operator values from one load. Use the smaller hourly limit and the larger core floor, selecting each independently. Zero is explicit on either side. Reject missing or invalid payload fields, invalid operator quota settings, or an unreadable operator file before touching quota state. Use operator defaults for an absent optional file or missing quota keys. Reservation diagnostics report both enforced values with each winner's origin, or both origins for equal values. Use the file and key for a configured operator value and identify operator defaults as defaults.
5. Reserve through the existing shared lock, session accounting, core quota sampling, and JSON record update. Outside a session, the helper succeeds without reading operator quota or spending a slot. Refusal, timeout, or helper failure stops the read before the repository request. Starting Python twice per read adds temporary overhead. Remove both subprocesses when Go provides the interoperable lock and record format and mixed Python/Go last-slot tests pass. Consider x only under its [entry rule](K-experimental-packages.md). See `factory/cli/src/tbhbdev/{cli.py,gh_app/shim.py,read/github.py,userconfig.py}` at `ec917d3c48cf`.

Run each linked-process case in a fresh session with the real Python helper and a sample of 1,100 core requests remaining. Require refusal and a repository request count of zero at the test endpoint. Assert the values and origins shown below in the reservation diagnostic. Compare `config show` to the Go request column.

| Operator quota | Go request | Enforced hourly limit | Enforced core floor |
| --- | --- | --- | --- |
| Limit 0, default floor | `--no-user-config`, defaults 300 and 1,000 | 0 (operator file) | 1,000 (both defaults) |
| Limit 30, default floor | Limit 0 from the worktree, default floor 1,000 | 0 (worktree) | 1,000 (both defaults) |
| Limit 0, default floor | Limit 40 and floor 900 from `TBHBDEV_CONFIG` | 0 (operator file) | 1,000 (operator default) |
| Limit 30, floor 1,200 | Limit 20 and floor 1,000 from the worktree | 20 (worktree) | 1,200 (operator file) |
| Limit 20, floor 1,000 | Limit 30 and floor 1,200 from the worktree | 20 (operator file) | 1,200 (worktree) |

Race an ordinary Python shim call and a Go repository read for the last slot of the same session. Exactly one caller succeeds under the shared lock.

## Git

Declare consumer-owned operations such as resolving a revision or reading a tree. Use them with `go-git/go-git/v5` inside `internal/adapters/git`. Use in-memory storage and go-billy `memfs` for object and ref tests. Use a real temporary repo for transitions whose semantics depend on Git. Issue 8 uses a separate stdlib worktree resolver for config and hooks. Only object and ref operations use this SDK, starting with their first port. [Discovery contract](D-config-sources.md) Sources include `factory/cli/src/tbhbdev/agent/worktree_checkout.py`, `agent/worktree_git.py`, `build_launch/brief.py` and `identity/commit/replay.py` at `ec917d3c48cf`.

| Operation requested by a port | Adapter code and reason |
| --- | --- |
| Resolve refs, inspect objects, normal checkout, supported sparse directory selection | Use go-git. Verify the resulting tree and index against a fixture. |
| Add or remove a linked worktree | Use system Git through this adapter. The evaluated v5 release lacks more than one worktrees. |
| Merge | Use go-git for fast-forward. Invoke Git for a real merge commit or conflict/index handling. |
| Rebase | Invoke Git for sequencer state and conflict handling. v5 lacks rebase. |
| Signed commit | Use system Git when operator-configured SSH signing, agent/key selection or hooks must run. Library signing with a supplied key doesn't establish that contract. |
| Sparse checkout with patterns or index semantics beyond the tested library operation | Use Git only for the required unsupported mode. Record its flags and a parity fixture before adding the fallback. |

Keep binary fallbacks enumerated and test their exact `argv` and status via the runner. Recheck them at dependency upgrades. Capability baseline is v5.19.4, `COMPATIBILITY.md` and `options.go` at `9efdc52bc7`. [go-git compatibility](https://github.com/go-git/go-git/blob/9efdc52bc77a6d64a1b98ac6df2f396ba1c4f72d/COMPATIBILITY.md) · [Go options](https://github.com/go-git/go-git/blob/9efdc52bc77a6d64a1b98ac6df2f396ba1c4f72d/options.go)
