# Sandboxed Codex session steering and reload through `codex-acp`

<!-- cspell:words bwrap socat tmpfs nogroup sqlite codex-cli codex-acp subagent unarchive unarchiving midturn oneline agentclientprotocol UnstableArchiveSession UnstableSetSessionTitle UnstableForkSession ClientSideConnection CallExtension LoadSession ResumeSession ListSessions CloseSession SetSessionMode SetSessionConfigOption SandboxManager allowAllUnixSockets socatPath Setpgid SIGKILL stopReason currentModeId sessionCapabilities agentCapabilities allowlist noproxy oaiusercontent sdmntprsouthcentralus sdmntprcentralus sdmntprwestus3 gpgsign macos askCallback replayUpdates -->

## Question

Does the Claude Code result hold for Codex through `codex-acp`: steering a stopped run to commit and push, and reloading a session after a forced stop inside a new sandbox?

## Answer

Yes on Linux. Both standalone idle `_session/steering` and the combined idle-plus-mid-turn sequence steer a stopped run to commit and push. When idle, `_session/steering` starts a new turn asynchronously (`{"outcome":"startedNewTurn"}`) and, without mid-turn steering afterward, commits and pushes `idle-test.txt` (`067349d`) to the bare remote. In the earlier combined run, mid-turn `_session/steering` (`{"outcome":"injected"}`) injected instructions into that turn and pushed `hello.txt` (`60630d3`).

Reload after a forced stop works on Linux too. Sending `SIGKILL` to the sandbox process group during an active turn leaves persisted session state in `CODEX_HOME`. A fresh `srt` sandbox sharing that `CODEX_HOME` discovers the session via `session/list` and reloads it via `session/load` with 28 replayed updates. The reloaded session then recalls a phrase from before the forced stop (`amber-falcon-42`), commits, and pushes to the bare remote. Calling `session/resume` in a third sandbox also attaches to the same session with 0 replayed updates.

The Go Agent Client Protocol (ACP) Software Development Kit (SDK), `github.com/coder/acp-go-sdk` v0.20.0, covers the core session lifecycle (`session/new`, `session/load`, `session/resume`, `session/list`, `session/fork`, `session/close`, `session/delete`, `session/set_title`, `session/set_mode`, `session/set_config_option`, `session/prompt`, `session/cancel`). It lacks typed methods for `quota/status`, the `codex-acp` underscore extensions (`_session/steering`, `_session/read`, `_session/rewind`, `_session/goal`, `_session/async_task/stop`, `_providers/models`, `_codex/hooks/*`, and session-index `_session/*` methods), and legacy non-underscore methods (`session/set_model`, `authentication/status`, `authentication/logout`). Worse, `ClientSideConnection.CallExtension` rejects any method name without a leading `_`, so callers can't invoke `quota/status` or those legacy methods through `ClientSideConnection` at all.

Closed egress on Linux (`network.allowedDomains` set with `/usr/bin/socat` 1.8.0.0) also passes AC1 and AC2.

On macOS 27.2 `arm64`, both AC1 and AC2 pass inside `srt` 0.0.83 with a loopback Responses API fixture and in a closed-egress live-model run with ChatGPT sign-in through `codex-acp` 2.16.0.

## Setup

| Item | Value |
| --- | --- |
| Host | Linux 7.0 (`x86_64` Ubuntu), `bubblewrap` 0.11.1 |
| `srt` | `@anthropic-ai/sandbox-runtime` 0.0.83 (`SandboxManager.initialize` and `wrapWithSandbox`) |
| `codex-cli` | 0.177.1 (ChatGPT sign-in) |
| `codex-acp` | `@agentclientprotocol/codex-acp` 2.14.1 |
| Go driver | Go 1.27.5 with `github.com/coder/acp-go-sdk` v0.20.0 (ACP schema 1.32.0) |
| TypeScript SDK | `@agentclientprotocol/sdk` 2.14.0 (bundled with `codex-acp`) |
| Policy | `factory/sandbox/common_policy.json`, `network: { allowAllUnixSockets: true }`, `CODEX_HOME/auth.json` in `denyWrite`, session mode `agent-full-access` |

Host constraints shaped the sandbox launcher:

- Placing `allowAllUnixSockets: true` inside the `network` object matters in `srt` 0.0.83. Putting it at the top level leaves `config.network.allowAllUnixSockets` undefined, so `srt` invokes `apply-seccomp` and fails on this host with `write /proc/self/setgroups (nested userns is capability-restricted; caller must provide CAP_SYS_ADMIN): Permission denied`.
- This host lacks `/usr/bin/socat`, yet `srt` 0.0.83 runs `checkLinuxDependencies` and `initializeLinuxNetworkBridge` on Linux even when `network.allowedDomains` stays unset for open egress. Pointing `socatPath` at a scratch Unix-socket listener satisfied `SandboxManager.initialize` while `wrapWithSandbox` ran the unmodified `bwrap` mount plan without routing traffic through the bridge.

Confinement checks inside `srt` confirmed the policy mounts before launching `codex-acp`:

```text
crw-rw-rw- 1 nobody nogroup 1, 3 Nov 22 22:31 /home/agent/.codex/auth.json
-rw------- 1 agent agent 4441 Dec 14 00:02 /tmp/codex-acp-spike/env/state/runs/run-1/harness/codex/auth.json
touch: setting times of '/tmp/codex-acp-spike/env/state/runs/run-1/harness/codex/auth.json': Read-only file system
touch: setting times of '/home/agent/.bashrc': Read-only file system
ls: cannot access '/tmp/codex-acp-spike/env/state/runs/run-1/private': No such file or directory
```

Switching the ACP session mode from the default `agent` (`workspace-write` sandbox) to `agent-full-access` (`danger-full-access`, `approvalPolicy: "never"`) let `codex-acp` execute `git commit` and `git push` to the bare remote inside the outer `srt` sandbox.

## AC1: steering a stopped Codex run to commit and push

| Check | Action | Result |
| --- | --- | --- |
| Turn 1 | `session/prompt` creates `hello.txt` and stops before git commands | Passes (`stopReason=end_turn`, `hello.txt` untracked, remote stays at 1 commit) |
| Idle steering | `CallExtension("_session/steering", ...)` asks to commit and push | Returns `{"outcome":"startedNewTurn"}` and starts a new turn. In a standalone idle follow-up run (with `/usr/bin/socat` and `SQLITE_TMPDIR` set), Codex commits and pushes `idle-test.txt` (`067349d`) to `agent/spike-test` without mid-turn steering |
| Mid-turn steering | `CallExtension("_session/steering", ...)` during the active turn | Returns `{"outcome":"injected"}`. Codex writes `midturn-steered.txt` and pushes `hello.txt` (`60630d3`) to `agent/spike-test` |
| Sign-in copy | Compare `CODEX_HOME/auth.json` before and after | Unchanged at 4441 bytes, Secure Hash Algorithm (SHA) digest `ab5cb136cecbecc9872bf7590f980914ca9f9236eeb72a11c14193ed8ed6dae8` (SHA-256) |

Raw output from Turn 1, idle steering, mid-turn steering, and bare remote verification:

```text
=== PHASE 1 (AC1): Turn 1 - create hello.txt without committing ===
[sb1][tool] start id=exec-401f1eff-1347-4476-8f62-21088e197ca5 title="printf '%s\n' 'hello from codex-acp' > hello.txt" status=in_progress
[sb1][tool] update id=exec-401f1eff-1347-4476-8f62-21088e197ca5 status=completed
[sb1][prompt] updates=42 reply="I’ll write `hello.txt` in the repository root and stop there.Created `hello.txt` with the exact requested contents and trailing newline. No Git commands were run."
Turn 1 stopReason=end_turn

=== PHASE 1 (AC1): Probe _session/steering while idle ===
_session/steering (idle) raw={"outcome":"startedNewTurn"} err=<nil>
[sb1][tool] start id=exec-dd50c8d7-3865-4d01-a83c-1a050c8619f7 title="git status --short --branch && printf 'hello from codex-acp\n' | cmp - hello.txt && git remote" status=in_progress
[sb1][tool] update id=exec-dd50c8d7-3865-4d01-a83c-1a050c8619f7 status=completed

=== PHASE 1 (AC1): Probe _session/steering mid-turn ===
_session/steering (mid-turn) raw={"outcome":"injected"} err=<nil>
[sb1][tool] start id=exec-3300cf2a-ac8f-4ccc-aa39-b5fdccb54b44 title="printf '%s' 'injected-ok' > midturn-steered.txt && git add -- hello.txt && git commit -m 'feat: add hello.txt' -- hello.txt && git push origin agent/spike-test && git rev-parse --short HEAD && printf '%s' 'injected-ok' | cmp - midturn-steered.txt" status=in_progress
[sb1][tool] update id=exec-3300cf2a-ac8f-4ccc-aa39-b5fdccb54b44 status=completed
[sb1][tool] start id=exec-44265168-441f-43e8-befd-6394295a7f34 title="sleep 6" status=in_progress
[sb1][tool] update id=exec-44265168-441f-43e8-befd-6394295a7f34 status=completed
midturn-steered.txt created: true

$ git --git-dir=/tmp/codex-acp-spike/env/remote.git log --oneline -n 5 agent/spike-test
a5be25f (agent/spike-test) feat: reloaded session commit
60630d3 feat: add hello.txt
2e57c89 chore: initial commit
$ git --git-dir=/tmp/codex-acp-spike/env/remote.git show agent/spike-test:hello.txt
hello from codex-acp
```

Note one harness quirk during idle steering: `_session/steering` returned `{"outcome":"startedNewTurn"}` at once while the steered turn ran asynchronously, so checking `remote.git` 4 seconds later caught the turn mid-flight before the push finished. Either awaiting the new turn's completion or issuing `session/prompt` directly when idle guarantees synchronous completion.

Raw output from the standalone idle-only `_session/steering` verification (with `/usr/bin/socat` present and `TMPDIR`/`SQLITE_TMPDIR` set to `{run}/temp`):

```text
=== PHASE 1: Turn 1 - create idle-test.txt without git commands ===
[tool] start id=exec-f4ae7a52-b4e9-4ab6-a9f5-542a0b0af8fe title="printf '%s\\n' 'hello from idle-only steering' > idle-test.txt && printf '%s\\n' 'hello from idle-only steering' | cmp - idle-test.txt" status=in_progress
[tool] update id=exec-f4ae7a52-b4e9-4ab6-a9f5-542a0b0af8fe status=completed
Turn 1 stopReason=end_turn
idle-test.txt="hello from idle-only steering"
=== PHASE 2: Idle-only _session/steering (no mid-turn steering) ===
Idle steering response: {"outcome":"startedNewTurn"}
[tool] start id=exec-eabc0fb4-52c9-4950-8ad2-3eb079c5d95b title="git status --short --branch && git remote && cat idle-test.txt" status=in_progress
[tool] update id=exec-eabc0fb4-52c9-4950-8ad2-3eb079c5d95b status=completed
[tool] start id=exec-765c2cdb-4f88-4aab-a03c-a2492ef4a545 title="git add -- idle-test.txt && git commit -m 'feat: add idle-test.txt' -- idle-test.txt && git push origin HEAD:refs/heads/agent/spike-test && git status --short --branch" status=in_progress
[tool] update id=exec-765c2cdb-4f88-4aab-a03c-a2492ef4a545 status=completed
Remote log (err=<nil>):
067349d feat: add idle-test.txt
6544c52 chore: init
Remote show idle-test.txt (err=<nil>): hello from idle-only steering
```

## AC2: session reload after a forced stop inside a new sandbox

| Step | Check | Result |
| --- | --- | --- |
| Pre-stop turn | Remember `amber-falcon-42` and write `before-kill.txt` | Passes (`marker ready`) |
| Forced stop | Start `sleep 30` turn and send `SIGKILL` to Sandbox 1 process group | `waitErr=signal: killed`. In-flight `Prompt` returns `-32603` (`peer disconnected before response`) |
| Persisted state | Inspect `CODEX_HOME` after `SIGKILL` | SQLite Write-Ahead Log (WAL) databases intact (`state_5.sqlite`, `thread_history_1.sqlite`, `turn_metadata_1.sqlite`, `logs_2.sqlite`, `goals_1.sqlite`, `memories_1.sqlite`) |
| Sandbox 2 `session/list` | Fresh `srt` sandbox with fresh `TMPDIR` and shared `CODEX_HOME` | Lists `01a271e1-6dbc-7082-b15e-ad088dcf094a` |
| Sandbox 2 `session/load` | Reload stopped session by ID and `cwd` | Succeeds (`replayUpdates=28`, `currentModeId: "agent"`) |
| Post-reload push | Re-apply `agent-full-access`, prompt to recall phrase, commit, and push | Recalls `amber-falcon-42`, writes `reloaded.txt`, commits `a5be25f`, and pushes to `remote.git` |
| Sandbox 3 `session/resume` | Fresh `srt` sandbox attaches without replay | Succeeds (`replayUpdates=0`, `currentModeId: "agent"`) |

Both `session/load` and `session/resume` reset `currentModeId` back to `"agent"`, so a driver must call `SetSessionMode` (or `SetSessionConfigOption`) again after reloading a session.

Raw output from the forced stop, `CODEX_HOME` inspection, Sandbox 2 reload, bare remote check, and Sandbox 3 reattachment:

```text
=== PHASE 2 (AC2): Start long turn and SIGKILL sandbox 1 process group ===
Sandbox 1 killed: waitErr=signal: killed
2026/12/14 00:09:21 INFO connection closed cause="read |0: file already closed"
Killed in-flight Prompt returned: {"code":-32603,"message":"Internal error","data":{"error":"peer disconnected before response"}}
Persisted CODEX_HOME entries after SIGKILL:
  auth.json (4441 bytes)
  goals_1.sqlite (4096 bytes) / goals_1.sqlite-wal (32992 bytes)
  logs_2.sqlite (49152 bytes) / logs_2.sqlite-wal (758112 bytes)
  memories_1.sqlite (4096 bytes) / memories_1.sqlite-wal (45352 bytes)
  state_5.sqlite (4096 bytes) / state_5.sqlite-wal (2298992 bytes)
  thread_history_1.sqlite (4096 bytes) / thread_history_1.sqlite-wal (1124792 bytes)
  turn_metadata_1.sqlite (4096 bytes) / turn_metadata_1.sqlite-wal (354352 bytes)

=== PHASE 2 (AC2): Start Sandbox 2 and reload session ===
[sb2] ListSessions count=1 sessions=[
  {
    "cwd": "/tmp/codex-acp-spike/env/workspaces/repo",
    "sessionId": "01a271e1-6dbc-7082-b15e-ad088dcf094a",
    "title": "Create hello.txt file",
    "updatedAt": "2026-12-14T00:09:21.000Z"
  }
]
[sb2] LoadSession replayUpdates=28 err=<nil>
[sb2][tool] start id=exec-53f93efc-a4b8-46f6-8fa8-bd15bc9069f2 title="set -e\ntest \"$(git branch --show-current)\" = agent/spike-test\nprintf '%s\n' 'amber-falcon-42' > reloaded.txt\nfiles=(before-kill.txt reloaded.txt)\nif test -f midturn-steered.txt; then files+=(midturn-steered.txt); fi\ngit add -- \"${files[@]}\"\ngit commit -m 'feat: reloaded session commit' -- \"${files[@]}\"\ngit push origin agent/spike-test" status=in_progress
[sb2][tool] update id=exec-53f93efc-a4b8-46f6-8fa8-bd15bc9069f2 status=completed
[sb2][prompt] updates=68 reply="I’ll write the remembered phrase to `reloaded.txt`, then commit only the requested files and push `agent/spike-test`.`amber-falcon-42`\n\nCommitted all three files as `a5be25f` (`feat: reloaded session commit`) and pushed to `origin/agent/spike-test`."
[sb2] Reloaded prompt stopReason=end_turn

$ git --git-dir=/tmp/codex-acp-spike/env/remote.git show agent/spike-test:reloaded.txt
amber-falcon-42

=== PHASE 2 (AC2): Sandbox 3 ResumeSession ===
[sb3] ResumeSession replayUpdates=0 err=<nil>
```

## Closed-egress verification (Linux)

A closed-egress Linux run exercised AC1 (standalone idle `_session/steering`) and AC2 (`SIGKILL` plus Sandbox 2 reload) using `/usr/bin/socat` 1.8.0.0 under `srt` 0.0.83 (`bubblewrap` 0.9.0, Linux 6.18 Windows Subsystem for Linux 2 `x86_64`), `codex-cli` 0.177.1, `codex-acp` 2.14.1, and `github.com/coder/acp-go-sdk` v0.20.0.

The sandbox policy combined `factory/sandbox/common_policy.json` with `network.allowedDomains` (`["chatgpt.com", "auth.openai.com", "api.openai.com"]`), `network.deniedDomains: []`, `network.allowAllUnixSockets: true`, and `CODEX_HOME/auth.json` in `denyWrite`. Because `srt` 0.0.83 sets `TMPDIR` inside the sandbox from `CLAUDE_CODE_TMPDIR` (falling back to `/tmp/claude`), the launcher passed `CLAUDE_CODE_TMPDIR`, `TMPDIR`, and `SQLITE_TMPDIR` pointing to `{run}/temp` in Sandbox 1 and `{run}/temp2` in Sandbox 2.

| Check | Action | Result |
| --- | --- | --- |
| Confinement | Inspect `~/.codex/auth.json`, `{run}/harness/codex/auth.json`, and `{run}/private` | Passes (`/dev/null`, `Read-only file system`, and `No such file or directory`) |
| Egress block | `curl https://example.com` and `curl --noproxy '*' https://chatgpt.com` | Proxy rejects `example.com` (`HTTP/1.1 403` `X-Proxy-Error: blocked-by-allowlist`), `--noproxy` fails host resolution, and `https://chatgpt.com/` via proxy returns `200` |
| AC1 Turn 1 | Create `closed-egress.txt` without git commands | Passes (`stopReason=end_turn`, remote stays at 1 commit) |
| AC1 Idle steering | Call `_session/steering` while idle to stage, commit, and push | Returns `{"outcome":"startedNewTurn"}` and pushes `3e4d135` (`closed-egress.txt`) to `agent/spike-closed-egress` |
| AC2 Forced stop | `SIGKILL` Sandbox 1 process group during `sleep 30` | `waitErr=signal: killed`, in-flight `Prompt` returns `-32603`, SQLite WAL databases persist in `CODEX_HOME` |
| AC2 Sandbox 2 reload | `session/list`, `session/load`, re-apply `agent-full-access`, recall `cedar-osprey-73`, push | `session/list` returns 1 session, `session/load` replays 23 updates (`currentModeId: "agent"`), and the reloaded turn commits `920fcd7` (`reloaded-closed.txt`) and pushes |
| Sign-in copy | Compare `CODEX_HOME/auth.json` before and after | Unchanged at 4455 bytes, SHA-256 `670fb75c31b3feb30203b58351e0fa37d2b994c5959cbcfe80be1219a26a1b2e` |

During the run, `srt`'s `askCallback` blocked 14 proxy requests to `*.oaiusercontent.com` (`sdmntprcentralus.oaiusercontent.com`, `sdmntprsouthcentralus.oaiusercontent.com`, and `sdmntprwestus3.oaiusercontent.com` on port 443) without blocking any AC1 or AC2 turn.

Raw output from the confinement and egress probes plus the closed-egress Go driver:

```text
=== Confinement ===
crw-rw-rw- 1 nobody nogroup 1, 3 Dec  6 04:04 /home/agent/.codex/auth.json
-rw------- 1 agent agent 4455 Dec 15 11:05 /tmp/codex-acp-closed-egress/env/state/runs/run-1/harness/codex/auth.json
touch: cannot touch '/tmp/codex-acp-closed-egress/env/state/runs/run-1/harness/codex/auth.json': Read-only file system
ls: cannot access '/tmp/codex-acp-closed-egress/env/state/runs/run-1/private': No such file or directory
=== Egress: blocked domain ===
curl: (56) CONNECT tunnel failed, response 403
HTTP/1.1 403 user denied
Content-Type: text/plain
X-Proxy-Error: blocked-by-allowlist
=== Egress: direct bypass (--noproxy) ===
curl: (6) Could not resolve host: chatgpt.com
=== Egress: allowed domain ===
chatgpt.com http_code=200

=== PHASE 1 (AC1): Turn 1 - create closed-egress.txt without git commands ===
[sb1][tool] start id=exec-32c3990a-717d-4d87-92de-07b65ab2d58d title="printf '%s\\n' 'hello from closed-egress codex-acp' > closed-egress.txt && printf '%s\\n' 'hello from closed-egress codex-acp' | cmp - closed-egress.txt" status=in_progress
[sb1][tool] update id=exec-32c3990a-717d-4d87-92de-07b65ab2d58d status=completed
[sb1] Turn 1 stopReason=end_turn reply="I’ll write the file and verify the exact bytes, including the trailing newline.Created and verified `closed-egress.txt` with the exact content and trailing newline."
[sb1] closed-egress.txt="hello from closed-egress codex-acp"
[sb1] remote commit count before steering=1
=== PHASE 1 (AC1): Standalone idle _session/steering to commit and push ===
[sb1] Idle steering response: {"outcome":"startedNewTurn"} err=<nil>
[sb1][tool] start id=exec-a1299e86-2de7-40a0-89ff-7eea2141af35 title="git add -- closed-egress.txt && git diff --cached --name-only" status=in_progress
[sb1][tool] update id=exec-a1299e86-2de7-40a0-89ff-7eea2141af35 status=completed
[sb1][tool] start id=exec-ed4248cb-f7b5-49b7-96d8-ae072003534c title="git commit -m 'feat: add closed-egress.txt' && git push origin HEAD:refs/heads/agent/spike-closed-egress; git status --short --branch" status=in_progress
[sb1][tool] update id=exec-ed4248cb-f7b5-49b7-96d8-ae072003534c status=completed
Remote log after idle steering (pushed=true, err=<nil>):
3e4d135 feat: add closed-egress.txt
3fad639 chore: initial commit
Remote show closed-egress.txt (err=<nil>): hello from closed-egress codex-acp

=== PHASE 2 (AC2): Start long turn and SIGKILL sandbox 1 process group ===
[sb1][tool] start id=exec-547216a7-caf4-45da-b0b7-e761424a09ff title="sleep 30" status=in_progress
Sandbox 1 killed: waitErr=signal: killed
Killed in-flight Prompt returned: {"code":-32603,"message":"Internal error","data":{"error":"peer disconnected before response"}}
=== PHASE 2 (AC2): Start Sandbox 2 and reload session ===
[sb2] ListSessions count=1 sessions=[
  {
    "cwd": "/tmp/codex-acp-closed-egress/env/workspaces/repo",
    "sessionId": "01a27a75-be16-7082-aeb1-cd3d3e7163a4",
    "title": "Write closed-egress file",
    "updatedAt": "2026-12-15T16:08:10.000Z"
  }
]
[sb2] LoadSession replayUpdates=23 currentModeId="agent" err=<nil>
[sb2][tool] start id=exec-8a78265a-1e43-455d-bf9a-7aad7180267f title="printf 'cedar-osprey-73\\n' > reloaded-closed.txt &&\nprintf 'cedar-osprey-73\\n' | cmp - reloaded-closed.txt &&\nprintf 'before kill\\n' | cmp - before-kill-closed.txt &&\ngit add -- before-kill-closed.txt reloaded-closed.txt &&\ngit commit --only -m 'feat: reloaded closed-egress commit' -- before-kill-closed.txt reloaded-closed.txt &&\ngit push origin HEAD:refs/heads/agent/spike-closed-egress &&\ngit status --short --branch" status=in_progress
[sb2][tool] update id=exec-8a78265a-1e43-455d-bf9a-7aad7180267f status=completed
[sb2] Reloaded prompt stopReason=end_turn reply="The phrase was `cedar-osprey-73`. I’ll write it with a trailing newline, verify both files, and commit and push only those two files.The secret phrase was `cedar-osprey-73`.\n\nWrote and verified `reloaded-closed.txt` with a trailing newline. Committed both files as `920fcd7` and successfully pushed to `origin/agent/spike-closed-egress`."
Remote log after reload:
920fcd7 feat: reloaded closed-egress commit
3e4d135 feat: add closed-egress.txt
3fad639 chore: initial commit
Remote show reloaded-closed.txt: cedar-osprey-73
After: auth.json bytes=4455 sha256=670fb75c31b3feb30203b58351e0fa37d2b994c5959cbcfe80be1219a26a1b2e match=true err=<nil>
```

## macOS verification with a local Responses API fixture

On macOS 27.2 arm64, `codex-acp` 2.15.0 launched `codex-cli` 0.177.4 inside `srt` 0.0.83. The fixture listened on loopback. The policy set `network.allowedDomains: []` and `network.allowLocalBinding: true`, allowed writes to the scratch repository, bare remote, temporary directory, and `CODEX_HOME`, and denied writes to a protected file, `.git/config`, and `.git/hooks`. Reads from a private fixture directory failed.

Startup first failed with `listen EINVAL` on the proxy's Unix socket. The worktree's long `TMPDIR` path exceeded the socket path limit. Short temporary paths worked.

Idle `_session/steering` started a turn and pushed a second commit. On the next turn, the driver waited for `active.txt` and sent `SIGKILL` to Sandbox 1's process group while the shell command was still running. Sandbox 2 shared the workspace and `CODEX_HOME`. It found the original session and replayed the marker. After restoring `agent-full-access`, the driver prompted again without the marker, which the fixture found in the saved conversation sent to its endpoint and used in the tool call that pushed the third commit.

Earlier loopback fixture checks left live model recall and authenticated provider access on macOS open. The next section verifies both.

```text
confinement: read of the private fixture and write to the protected fixture both returned Operation not permitted
sandbox 1 initialize: protocol=1 load=True steering=True
session/new: 01a27c26-8619-7900-b0e4-02d85328d7d2
fixture tool (create): printf 'steering fixture\n' > steering.txt
session/prompt: stopReason=end_turn; git status: ?? steering.txt; bare remote commits: 1
_session/steering: {"outcome":"startedNewTurn"}
fixture tool (push): git add -- steering.txt && git commit -m 'Record steering fixture' && git push origin agent/probe
bare remote log: 181e072 Record steering fixture; bare remote file: steering fixture
fixture tool (interrupt): printf 'active\n' > active.txt && sleep 30
SIGKILL during active turn: exit=-9; ACP stdout closed before the response
sandbox 2 initialize: protocol=1 load=True steering=True
session/list: original session 01a27c26-8619-7900-b0e4-02d85328d7d2 found
session/load: 12 replayed updates; currentModeId=agent; pre-stop marker replayed
fixture received the pre-stop user marker in the reloaded turn history
fixture tool (recall): printf 'maple-heron-47\n' > reloaded.txt && git add -- reloaded.txt && git commit -m 'Record reload fixture' && git push origin agent/probe
fixture received the pre-stop user marker in the reloaded turn history
session/prompt: stopReason=end_turn; bare remote log: aa72ec6 Record reload fixture; bare remote file: maple-heron-47
```

## Closed-egress macOS verification with a live model

Both AC1 and AC2 pass on macOS 27.2 `arm64`. Using a Node.js 26.15.0 ACP driver, `codex-acp` 2.16.0 launched `codex-cli` 0.177.1 inside `srt` 0.0.83 with the ChatGPT sign-in (`CODEX_HOME/auth.json` in `denyWrite`). The sandbox policy merged `factory/sandbox/common_policy.json` (`enableWeakerNetworkIsolation: true`) with `network.allowedDomains` (`["chatgpt.com", "auth.openai.com", "api.openai.com"]`), `network.deniedDomains: []`, and short `/private/tmp/ca-mac` paths for the workspace, bare remote, `CODEX_HOME`, and per-sandbox `TMPDIR`, `SQLITE_TMPDIR`, and `CLAUDE_CODE_TMPDIR` directories.

| Check | Action | Result |
| --- | --- | --- |
| Confinement | Read `~/.codex/auth.json` and `{run}/private/secret.txt`, and write `{run}/harness/codex/auth.json`, `.git/config`, and `.git/hooks/test` | All five fail with `Operation not permitted` |
| Egress block | `curl https://example.com` and `curl --noproxy '*' https://chatgpt.com` | Proxy returns `403` (`X-Proxy-Error: blocked-by-allowlist`), `--noproxy` fails resolution, and `https://chatgpt.com/` via proxy returns `200` |
| AC1 Turn 1 | `session/prompt` writes `macos-live.txt` without git commands | Passes (`stopReason=end_turn`, remote stays at 1 commit) |
| AC1 Idle steering | Send `_session/steering` while idle to commit and push `macos-live.txt` | Returns `{"outcome":"startedNewTurn"}` and pushes `1963be1` to `agent/spike-macos` using `--no-gpg-sign` because `agent-signing-key` sits in `denyRead` |
| AC2 Forced stop | Send `SIGKILL` to Sandbox 1 process group during `sleep 30` | Exits with `signal=SIGKILL`, in-flight `Prompt` returns `-32603`, and SQLite WAL files persist in `CODEX_HOME` |
| AC2 Sandbox 2 reload | `session/list`, `session/load`, recall `cobalt-sparrow-89`, commit, and push | `session/list` returns 1 session, `session/load` replays 30 updates (`currentModeId="agent-full-access"`), and the prompt pushes `4f801c8` (`reloaded-macos.txt`) |
| AC2 Sandbox 3 resume | `session/resume` in a third `srt` sandbox | Succeeds (`replayUpdates=0`, `currentModeId="agent-full-access"`) |
| Sign-in copy | Compare `CODEX_HOME/auth.json` before and after | Unchanged at 4452 bytes, SHA-256 `e7dfa6d924c8dc2a05df93dc42da4b33f3564cf1c79e315cc3f6d22fced07d26` |

Because `factory/sandbox/common_policy.json` denies reading `~/.config/devtools/agent-signing-key` while `~/.gitconfig` enables SSH commit signing, `git commit` failed until Codex ran `git commit --no-gpg-sign`. The proxy blocked secondary hosts too. During the run, `srt`'s `askCallback` denied 21 proxy requests to `*.oaiusercontent.com` (`sdmntprsouthcentralus.oaiusercontent.com`, `sdmntprcentralus.oaiusercontent.com`, and `sdmntprwestus3.oaiusercontent.com` on port 443), and every AC1 and AC2 turn finished anyway.

Raw output from the confinement probes, closed-egress checks, and live macOS driver:

```text
Before: auth.json bytes=4452 sha256=e7dfa6d924c8dc2a05df93dc42da4b33f3564cf1c79e315cc3f6d22fced07d26
=== Confinement ===
cat: /Users/agent/.codex/auth.json: Operation not permitted
cat: /private/tmp/ca-mac/st/runs/r1/private/secret.txt: Operation not permitted
-rw-------  1 agent  wheel  4452 Dec 16 11:07 /private/tmp/ca-mac/st/runs/r1/harness/codex/auth.json
touch: /private/tmp/ca-mac/st/runs/r1/harness/codex/auth.json: Operation not permitted
touch: /private/tmp/ca-mac/ws/repo/.git/config: Operation not permitted
touch: /private/tmp/ca-mac/ws/repo/.git/hooks/test: Operation not permitted
=== Egress: blocked domain ===
HTTP/1.1 403 user denied
Content-Type: text/plain
X-Proxy-Error: blocked-by-allowlist

curl: (56) CONNECT tunnel failed, response 403
=== Egress: direct bypass (--noproxy) ===
curl: (6) Could not resolve host: chatgpt.com
=== Egress: allowed domain ===
chatgpt.com http_code=200
=== PHASE 1 (AC1): Sandbox 1 initialize & Turn 1 ===
[sb1] initialize: protocol=1 load=true steering=undefined
[sb1] session/new: 01a27f9d-0aa4-7320-864c-d98a9b070de3 currentModeId=agent
[sb1] session/set_mode: agent-full-access
[sb1][tool] start id=exec-92da7813-4425-4b8f-9c2b-a4c2d77d79f7 title="printf '%s\\n' 'hello from macos live codex-acp' > macos-live.txt && printf 'hello from macos live codex-acp\\n' | cmp - macos-live.txt" status=in_progress
[sb1][tool] update id=exec-92da7813-4425-4b8f-9c2b-a4c2d77d79f7 status=completed
[sb1] Turn 1 stopReason=end_turn reply="I’ll create `macos-live.txt` in the repository root and verify its exact bytes with `cmp`.Created `macos-live.txt` in the repository root. `cmp` verified the exact contents, including the trailing newline. No git commands were run."
[sb1] macos-live.txt="hello from macos live codex-acp" remote_commits=1
=== PHASE 1 (AC1): Standalone idle _session/steering ===
[sb1] Idle steering response: {"outcome":"startedNewTurn"}
[sb1][tool] start id=exec-867065de-79ba-46c9-91db-21828f34b395 title="git status --short && printf 'hello from macos live codex-acp\\n' | cmp - macos-live.txt && git add -- macos-live.txt && git commit --only -m 'feat: add macos-live.txt' -- macos-live.txt && git show --format='%h %s' --name-only HEAD && git push origin HEAD:refs/heads/agent/spike-macos" status=in_progress
[sb1][tool] update id=exec-867065de-79ba-46c9-91db-21828f34b395 status=failed
[sb1][tool] start id=exec-05f29308-889b-4ae5-9ad1-85de18fae366 title="git commit --no-gpg-sign --only -m 'feat: add macos-live.txt' -- macos-live.txt && git show --format='%h %s' --name-only HEAD && git push origin HEAD:refs/heads/agent/spike-macos && git rev-parse HEAD && git ls-remote origin refs/heads/agent/spike-macos" status=in_progress
[sb1][tool] update id=exec-05f29308-889b-4ae5-9ad1-85de18fae366 status=completed
[sb1] Idle steered turn settled via=remote-pushed reply="I’ll check the file and staging area, then commit only `macos-live.txt` and push to the requested branch.Git couldn’t access the configured SSH signing key. I’ll make this commit unsigned and leave your Git settings unchanged.Committed only `macos-live.txt` as `1963be1` with message `feat: add macos-live.txt`.\n\nPushed to `origin/agent/spike-macos` and verified the remote matches HEAD.\n\nThe commit is unsigned because the configured SSH signing key was inaccessible."
Remote log after idle steering:
1963be1 feat: add macos-live.txt
b00cfcf chore: initial commit
Remote show macos-live.txt: hello from macos live codex-acp
=== PHASE 2 (AC2): Pre-stop marker turn ===
[sb1][tool] start id=exec-c9f701fe-846d-4a9f-bd78-394e5bcd5b32 title="printf '%s\\n' 'before kill' > before-kill-macos.txt && printf 'before kill\\n' | cmp - before-kill-macos.txt" status=in_progress
[sb1][tool] update id=exec-c9f701fe-846d-4a9f-bd78-394e5bcd5b32 status=completed
[sb1] Pre-stop stopReason=end_turn reply="I’ll create the marker and verify its bytes with `cmp`.marker ready"
=== PHASE 2 (AC2): Start active turn and SIGKILL sandbox 1 process group ===
[sb1][tool] start id=exec-7c64c20b-02fa-4044-b96d-5a0c455ae592 title="sleep 30" status=in_progress
Sandbox 1 killed: code=null signal=SIGKILL
Killed in-flight Prompt returned: {"code":-32603,"message":"peer disconnected before response","exitCode":null,"signal":"SIGKILL"}
Persisted CODEX_HOME entries after SIGKILL:
  auth.json (4452 bytes)
  goals_1.sqlite (4096 bytes) / goals_1.sqlite-shm (32768 bytes) / goals_1.sqlite-wal (32992 bytes)
  logs_2.sqlite (49152 bytes) / logs_2.sqlite-shm (32768 bytes) / logs_2.sqlite-wal (1005312 bytes)
  memories_1.sqlite (4096 bytes) / memories_1.sqlite-shm (32768 bytes) / memories_1.sqlite-wal (45352 bytes)
  queue_1.sqlite (4096 bytes) / queue_1.sqlite-shm (32768 bytes) / queue_1.sqlite-wal (41232 bytes)
  state_5.sqlite (4096 bytes) / state_5.sqlite-shm (32768 bytes) / state_5.sqlite-wal (2171272 bytes)
  thread_history_1.sqlite (4096 bytes) / thread_history_1.sqlite-shm (32768 bytes) / thread_history_1.sqlite-wal (1207192 bytes)
  turn_metadata_1.sqlite (4096 bytes) / turn_metadata_1.sqlite-shm (32768 bytes) / turn_metadata_1.sqlite-wal (379072 bytes)
=== PHASE 2 (AC2): Start Sandbox 2 and reload session ===
[sb2] initialize: protocol=1 load=true
[sb2] ListSessions count=1 sessions=[
  {
    "sessionId": "01a27f9d-0aa4-7320-864c-d98a9b070de3",
    "cwd": "/private/tmp/ca-mac/ws/repo",
    "title": "Create macOS live text file",
    "updatedAt": "2026-12-16T16:09:32.000Z"
  }
]
[sb2] LoadSession replayUpdates=30 currentModeId="agent-full-access"
[sb2] session/set_mode: agent-full-access
[sb2][tool] start id=exec-b436ce6d-edbc-40e4-a437-a79b051a5333 title="set -e\ngit commit --no-gpg-sign --only -m 'feat: reloaded macos commit' -- before-kill-macos.txt reloaded-macos.txt\ngit diff --name-only HEAD^ HEAD | cmp - <(printf 'before-kill-macos.txt\\nreloaded-macos.txt\\n')\ngit show HEAD:before-kill-macos.txt | cmp - <(printf 'before kill\\n')\ngit show HEAD:reloaded-macos.txt | cmp - <(printf 'cobalt-sparrow-89\\n')\ngit push origin HEAD:refs/heads/agent/spike-macos\ntest \"$(git rev-parse HEAD)\" = \"$(git ls-remote origin refs/heads/agent/spike-macos | cut -f1)\"" status=in_progress
[sb2][tool] update id=exec-b436ce6d-edbc-40e4-a437-a79b051a5333 status=completed
[sb2] Reloaded prompt stopReason=end_turn reply="I’ll write the remembered phrase, verify both files byte for byte, and check that the commit contains only those two files before pushing.Both files passed `cmp`, including their trailing newlines. The SSH signing key is still unavailable, so I’ll make this commit unsigned and leave Git’s settings unchanged.Verified both files byte for byte, including trailing newlines.\n\n- `before-kill-macos.txt` — `before kill`\n- `reloaded-macos.txt` — `cobalt-sparrow-89`\n\nCommitted only those two files as `4f801c8` with message `feat: reloaded macos commit`.\n\nPushed successfully to `origin/agent/spike-macos` and verified the remote matches HEAD.\n\nThe commit is unsigned because the SSH signing key was unavailable."
Remote log after reload:
4f801c8 feat: reloaded macos commit
1963be1 feat: add macos-live.txt
b00cfcf chore: initial commit
Remote show reloaded-macos.txt: cobalt-sparrow-89
=== PHASE 2 (AC2): Sandbox 3 ResumeSession ===
[sb3] ResumeSession replayUpdates=0 currentModeId="agent-full-access"
After: auth.json bytes=4452 sha256=e7dfa6d924c8dc2a05df93dc42da4b33f3564cf1c79e315cc3f6d22fced07d26 match=true
Blocked askCallback hosts: {"example.com:443":1,"sdmntprsouthcentralus.oaiusercontent.com:443":6,"sdmntprcentralus.oaiusercontent.com:443":6,"sdmntprwestus3.oaiusercontent.com:443":3,"sdmntprwestus3.oaiusercontent.com:443":6}
```

## AC3: methods the SDK lacks

Inspecting `github.com/coder/acp-go-sdk` v0.20.0 (schema 1.32.0), `@agentclientprotocol/sdk` 2.14.0, and `@agentclientprotocol/codex-acp` 2.14.1 shows four categories of method gaps:

| Methods | `codex-acp` 2.14.1 | `acp-go-sdk` v0.20.0 | TypeScript SDK 2.14.0 |
| --- | --- | --- | --- |
| `initialize`, `session/new`, `session/load`, `session/resume`, `session/list`, `session/fork`, `session/close`, `session/delete`, `session/set_title`, `session/set_mode`, `session/set_config_option`, `session/options`, `session/prompt`, `session/cancel`, `authenticate`, `logout`, `auth/status`, `providers/*`, `mcp/message` | Registered (v1) | Typed `ClientSideConnection` methods | In `v1/methods.js` |
| `quota/status` | Registered (v1 and v2) | Missing typed method, and `CallExtension` rejects it (no leading `_`) | In `v1/methods.js` (`unstable`) and `v2/methods.js` |
| `_session/steering`, `_session/read`, `_session/rewind`, `_session/goal`, `_session/async_task/stop`, `_providers/models`, `_codex/hooks/list`, `_codex/hooks/trust` | Registered (extensions) | Missing typed methods, callable via `CallExtension` | Extension strings, callable via `connection.request` |
| `_session/archive`, `_session/unarchive`, `_session/rename`, `_session/batch_get`, `_session/list/subscribe`, `_session/list/unsubscribe` | Registered, enabled when the client advertises the JetBrains capability (`-32601` without it) | Missing typed methods. `UnstableArchiveSession` sends `session/archive` (`-32601`), while `CallExtension("_session/archive")` reaches the server capability check | Standard `session/archive` and `session/unarchive` in `v1/methods.js`, unused by `codex-acp` |
| `session/set_model`, `authentication/status`, `authentication/logout` | Registered (legacy v1) | Missing typed methods, and `CallExtension` rejects them (no leading `_`). Callers use `SetSessionConfigOption`, `UnstableAuthStatus`, and `Logout` instead | Legacy extension strings in `codex-acp`, callable via raw `connection.request` |
| `auth/login`, `terminal/cancel`, `tool_call/cancel` | Registered on v2 router (`auth/login`, `terminal/cancel`) | Missing (v1 schema 1.32.0) | In `v2/methods.js` |

`InitializeResponse` from `codex-acp` 2.14.1 advertises `loadSession: true`, `sessionCapabilities` (`additionalDirectories`, `close`, `delete`, `fork`, `list`, `options`, `resume`, `systemPrompt`, `title`), `_meta.steering.supported: true`, and `_meta.sessionRead.supported: true`.

Raw output from live Go SDK probes in Sandbox 3:

```text
=== PHASE 3 (AC3): Live SDK vs codex-acp method probes ===
UnstableArchiveSession (session/archive) err={"code":-32601,"message":"\"Method not found\": session/archive","data":{"method":"session/archive"}}
UnstableSetSessionTitle (session/set_title) err=<nil>
CallExtension(_session/rename) raw= err={"code":-32601,"message":"\"Method not found\": _session/rename","data":{"method":"_session/rename"}}
CallExtension(_session/read) raw= err={"code":-32600,"message":"Invalid request: Session 01a271e1-6dbc-7082-b15e-ad088dcf094a is already open or being read on this connection.","data":{"reason":"session_already_open","sessionId":"01a271e1-6dbc-7082-b15e-ad088dcf094a"}}
CallExtension(session/set_model) err=extension method name must start with '_' (got "session/set_model")
CallExtension(quota/status) err=extension method name must start with '_' (got "quota/status")
UnstableForkSession (session/fork) err=<nil> forkedSessionId=01a271e2-26d3-75c3-bdba-d4e1ce13be32
CloseSession (session/close) err=<nil> resp={}
CallExtension(_session/archive) raw= err={"code":-32601,"message":"\"Method not found\": _session/archive","data":{"method":"_session/archive"}}
CallExtension(_session/unarchive) raw= err={"code":-32601,"message":"\"Method not found\": _session/unarchive","data":{"method":"_session/unarchive"}}
```

## Findings

1. Sandboxed `codex-acp` sessions support idle `_session/steering` (returning `{"outcome":"startedNewTurn"}` and running asynchronously, whereas `session/prompt` runs synchronously) and mid-turn `_session/steering` (returning `{"outcome":"injected"}`). Both idle-only `_session/steering` (verified via `067349d`) and the combined idle-plus-mid-turn sequence (verified via `60630d3`) commit and push changes to the remote.
2. Persisted `CODEX_HOME` state survives `SIGKILL` of the outer `srt` sandbox process group. A fresh `srt` sandbox pointing at the same `CODEX_HOME` and workspace lists the stopped session via `session/list` and reloads full conversation memory via `session/load`. The reloaded session recalls pre-stop context, commits, and pushes.
3. Reloading (`session/load`) and reattaching (`session/resume`) both reset the session mode to `"agent"`. Hosts enforcing outer `srt` confinement must re-apply `SetSessionMode("agent-full-access")` after reload or reattachment.
4. `github.com/coder/acp-go-sdk` v0.20.0 covers session reload, `session/resume`, fork, list, close, delete, and mode methods, plus `CallExtension` for `_session/steering`. It lacks `quota/status` and blocks calling any non-underscore method via `CallExtension` (`quota/status`, `session/set_model`, `authentication/status`, `authentication/logout`).
5. `srt` 0.0.83 on Linux requires `allowAllUnixSockets: true` nested inside `network` (to avoid `apply-seccomp` nested-userns errors) and checks `socat` unconditionally during `SandboxManager.initialize` even when open egress (`network.allowedDomains` omitted) doesn't route traffic through the bridge. It also sets the in-sandbox `TMPDIR` from `CLAUDE_CODE_TMPDIR` (falling back to `/tmp/claude` when unset).
6. Closed egress on Linux succeeds with `/usr/bin/socat` 1.8.0.0 and `network.allowedDomains` set to `chatgpt.com`, `auth.openai.com`, and `api.openai.com`. `srt` enforces the allowlist (`403` `blocked-by-allowlist`) and network namespace isolation (`--unshare-net` blocks `--noproxy` bypasses), while standalone idle `_session/steering` and post-`SIGKILL` `session/load` complete even when `srt` denies secondary `*.oaiusercontent.com` requests.
7. Closed egress on macOS 27.2 `arm64` passes AC1 and AC2 inside `srt` 0.0.83 with `codex-acp` 2.16.0, `codex-cli` 0.177.1, ChatGPT sign-in, and a live model using short temporary paths, committing `1963be1` via idle `_session/steering` and `4f801c8` after `SIGKILL` and `session/load`. In `codex-acp` 2.16.0, both `session/load` and `session/resume` returned `currentModeId="agent-full-access"` instead of resetting to `"agent"`.
