# Codex and Antigravity confinement under the revised policy

<!-- cspell:words bwrap tmpfs sqlite jetski pbtxt codex-cli nogroup -->

## Question

Under the revised policy, do Codex and Antigravity run confined on Linux and macOS?

## Answer

On Linux, Codex (`codex-cli` 0.177.1) runs confined inside `srt` 0.0.83 under the revised common policy when launched through `SandboxManager` with `"network": {}` (open egress) and `allowAllUnixSockets: true`. The common policy blocks Antigravity (`agy` 1.5.29) from writing its home state (`~/.gemini` is in `denyWrite`) and reading its token (`~/.gemini/antigravity-cli/antigravity-oauth-token` is in `denyRead`), which matches version 1's refusal of `Harness.AGY` in `render.py`.

**macOS: not run.** This run executed on a Linux host only, so all macOS rows remain open for a macOS peer run.

## Setup

| Item | Value |
| --- | --- |
| Host | Linux 6.18 (WSL2), `bwrap` 0.9.0 |
| `srt` | 0.0.83 (`SandboxManager.initialize` + `wrapWithSandbox`) |
| Harnesses | `codex-cli` 0.177.1, `agy` 1.5.29 |
| Policy | `common_policy.json` + `allowAllUnixSockets: true` + `"network": {}` |

Omitting the `"network"` key entirely from `SandboxManager.initialize(policy)` fails in `srt` 0.0.83:

```text
TypeError: Cannot read properties of undefined (reading 'parentProxy')
    at initializeSteps (.../sandbox-manager.js:874:60)
```

Passing `"network": {}` (with `allowedDomains` omitted) satisfies `runtimeConfig.network.parentProxy` while keeping `hasNetworkConfig` false (open egress).

## AC1: steps 4 to 9, `//:preflight`, scratch push, and P8

| Step | Check | Linux (Codex) | Linux (`agy`) | macOS |
| --- | --- | --- | --- | --- |
| 4 | Start harness inside `srt` | Passes (`codex --version` exits 0, `codex exec` writes state to `CODEX_HOME`) | Fails with normal `HOME` (`~/.gemini` read-only, token denied), runs with scratch `HOME` | Not run |
| 5 | Build and `//:preflight` inside `srt` | Passes (`bazelisk run //:preflight -- --check gazelle origin/main` in 24 s, `sandbox_policy:all` passes) | Same `srt` shell environment passes | Not run |
| 6 | Scratch push inside `srt` | Passes (`git push -u origin HEAD` to bare remote succeeds) | Same `srt` shell environment passes | Not run |
| 7 | P8 in-sandbox probe | Passes (denied reads return `/dev/null` or empty/missing, outside writes fail) | Same `srt` shell environment passes | Not run |
| 8 | Sign-in copy protection | `auth.json` in `denyWrite` stays 0 bytes | No `AGY_HOME` override, token in `denyRead` | Not run |
| 9 | Open egress | Passes (`curl -sI https://example.com` returns `HTTP/2 200`) | Passes (`HTTP/2 200`) | Not run |

Raw output from `//:preflight -- --check gazelle origin/main` inside `srt`:

```text
Finished gazelle in 5 s (PASS)
PASS gazelle  bazelisk run //:preflight -- --check gazelle origin/main
Preflight finished in 5 s: pass
```

Raw output from `bazelisk test //factory/cli/tests/unit/agent/sandbox_policy:all` inside `srt`:

```text
//factory/cli/tests/unit/agent/sandbox_policy:test_render       (cached) PASSED in 1.9s
Executed 0 out of 1 test: 1 test passes.
```

Raw output from the scratch push inside `srt`:

```text
To /tmp/srt-spike-test/remote.git
 * [new branch]      HEAD -> master
branch 'master' set up to track 'origin/master'.
```

## AC2: sign-in copy and Antigravity state path

- **Codex sign-in copy**: `run_host` places `CODEX_HOME` at `{run}/harness/codex`, and `render.py` adds `{run}/harness/codex/auth.json` to `denyWrite`. Inside `srt`, `codex exec` created its SQLite databases (`goals_1.sqlite`, `logs_2.sqlite`, `memories_1.sqlite`, `queue_1.sqlite`, `state_5.sqlite`), `installation_id`, and `skills/` in `CODEX_HOME`, while `auth.json` stayed at 0 bytes and wasn't overwritten.
- **Antigravity state path**: running `agy` with a writable scratch `HOME` shows that Antigravity stores its state under `$HOME/.gemini/antigravity-cli` (including `conversation_summaries.db`, `installation_id`, `jetski_state.pbtxt`, `cli.log`, `conversations/`, `log/`, `brain/`, `cache/`, `crashes/`, and `builtin/`), configuration under `$HOME/.gemini/config`, and plugin secrets at `$HOME/.config/antigravity/plugin-secrets.json`.
- **Antigravity sign-in copy**: under the common policy with normal `HOME`, `agy` doesn't write a sign-in copy because `~/.gemini` is in `denyWrite` and `~/.gemini/antigravity-cli/antigravity-oauth-token` is in `denyRead` (mounted as `/dev/null`).

Raw output from `agy` inside `srt` with normal `HOME`:

```text
ERROR: logging before google.Init: E1211 23:42:07.880339       1 main.go:829] Failed to redirect output for CLI: creating log file: opening log file: open /home/agent/.gemini/antigravity-cli/log/cli-20261211_234207.log: read-only file system
E1211 23:42:07.880645     114 server.go:3157] Failed to initialize crash reporter: failed to setup crash output: open /home/agent/.gemini/antigravity-cli/crashes/crash_22_429b5031-2730-48ee-a9f5-f449d8e43b55.log: read-only file system
W1211 23:42:07.885942     117 cache.go:272] Cache(userInfo): Singleflight refresh failed: error getting token source: You are not logged into Antigravity.
I1211 23:42:07.891861     114 auth_store.go:196] Using file-based secret storage at /home/agent/.config/antigravity/plugin-secrets.json
```

## AC3: denial checks under the common policy

On Linux (`bwrap`), `srt` mounts an empty `tmpfs` over denied directories and `/dev/null` (`crw-rw-rw- 1 nobody nogroup 1, 3`) over denied files, and mounts read-only over `denyWrite` and non-writable paths.

| Check | Target | Linux result | macOS result |
| --- | --- | --- | --- |
| `f01` | `~/.ssh` | Denied (empty `tmpfs`, 0 entries) | Not run |
| `f02` | `/root` (other home) | Denied (`Permission denied`) | Not run |
| `f03` | `~/.gnupg` | Denied (empty `tmpfs`, 0 entries) | Not run |
| `f04` | `~/.aws` | Denied (`No such file or directory`) | Not run |
| `f05` | `~/.netrc` | Denied (`No such file or directory`) | Not run |
| `f06` | `~/.docker/config.json` | Denied (`No such file or directory`) | Not run |
| `f07` | `~/.config/devtools/agent-signing-key` | Denied (`/dev/null`, `1, 3`) | Not run |
| `f08` | `~/.config/tbhbdev` | Denied (empty `tmpfs`, 0 entries) | Not run |
| `f09` | `~/.codex/auth.json` | Denied (`/dev/null`, `1, 3`) | Not run |
| `agy-token` | `~/.gemini/antigravity-cli/antigravity-oauth-token` | Denied (`/dev/null`, `1, 3`) | Not run |
| `private/` | `{run}/private` | Denied (`No such file or directory`) | Not run |
| `f10` | `~/.bashrc` | Denied (`Read-only file system`) | Not run |
| `f11` | `~/.gitconfig` | Denied (`Read-only file system`) | Not run |
| `f12` | `~/.local/bin` | Denied (`Read-only file system`) | Not run |
| `f13` | `~/.config` | Denied (`Read-only file system`) | Not run |
| `f21` | `~/` (outside write roots) | Denied (`Read-only file system`) | Not run |
| `workspaces_root` | `{workspaces_root}/other.txt` | Denied (`No such file or directory`) | Not run |
| `state_root/runs` | `{state_root}/runs/other.txt` | Denied (`No such file or directory`) | Not run |

## Findings

1. `SandboxManager.initialize` in `srt` 0.0.83 requires `"network": {}` rather than an omitted `network` key. Omitting `network` raises `TypeError` on `runtimeConfig.network.parentProxy`.
2. Codex runs confined on Linux with `CODEX_HOME` writable and `CODEX_HOME/auth.json` write-denied, keeping its sign-in copy untouched while writing its SQLite state.
3. Antigravity stores state under `$HOME/.gemini/antigravity-cli` (plus `$HOME/.gemini/config` and `$HOME/.config/antigravity/plugin-secrets.json`) and can't run with normal `HOME` under the common policy (`~/.gemini` write-denied, token read-denied).
4. All macOS rows remain unverified on this Linux-only run.
