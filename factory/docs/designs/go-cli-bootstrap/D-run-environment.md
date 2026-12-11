---
type: Design Appendix
title: Run and harness environment
description: Map process and harness inputs to their consumers and identify child-only settings.
tags: [cli, go, config, design]
status: draft
parent: README.md
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Run and harness environment

[Design overview](README.md)

These rows continue the [environment reference](D-environment.md). These bindings are process-only, including the `paths.*` inputs. Handoff rows describe reads from the run host's constructed child environment.

| Variable | Go key or disposition | Type | Default when absent | Owning command | Secret ref |
| --- | --- | --- | --- | --- | --- |
| `ANTIGRAVITY_APP_DATA_DIR` | `runtime.antigravity_data` | directory | search recorded brain and default under ~/.gemini/antigravity-cli | identity | No |
| `ANTIGRAVITY_CONVERSATION_ID` | `runtime.antigravity_conversation` | conversation ID | absent | identity, `gh` shim | No |
| `ANTIGRAVITY_LS_VERSION` | `runtime.antigravity_version` | version | unknown | identity | No |
| `CLAUDE_CODE_ENTRYPOINT` | `runtime.claude_entrypoint` | surface name | unknown | identity | No |
| `CLAUDE_CODE_EXECPATH` | `runtime.claude_execpath` | executable path | unknown version | identity | No |
| `CLAUDE_CODE_SESSION_ID` | `runtime.claude_session` | session ID | absent | agent launch, identity, `gh` shim | No |
| `CLAUDE_CODE_TMPDIR` | `runtime.claude_tmpdir` | directory | run temp dir | agent run handoff | No |
| `CLAUDE_CONFIG_DIR` | `paths.claude_config` | directory | ~/.claude | install, identity, telemetry | No |
| `CLAUDE_EFFORT` | `runtime.claude_effort` | effort name | root session record | identity | No |
| `CLAUDE_ENV_FILE` | `runtime.claude_env_file` | path | skip session export | install hook | No |
| `CLAUDE_PROJECT_DIR` | `runtime.claude_project_dir` | directory | absent | identity | No |
| `CODEX_HOME` | `paths.codex_home` | directory | ~/.codex | install, identity, `gh` shim | No |
| `CODEX_SESSION_ID` | `runtime.codex_session` | session ID | absent | identity, `gh` shim | No |
| `CODEX_THREAD_ID` | `runtime.codex_thread` | thread ID | raw session ID for attribution | identity, `gh` shim | No |
| `CODEX_VERSION` | `runtime.codex_version` | version | unknown | identity | No |
| `COLUMNS` | `runtime.columns` | integer | tmux pane width or 80 | installed status line | No |
| `DOCKER_CONFIG` | `runtime.docker_config` | credential directory | run temp dir/docker | agent run handoff | Yes |
| `GIT_COMMITTER_EMAIL` | `runtime.committer_email` | email | consult Git identity | `gh` shim, pre-push guard | No |
| `GIT_SSL_CAINFO` | `runtime.git_ssl_cainfo` | CA bundle path | Git trust defaults | agent launch, version heal | No |
| `HTTPS_PROXY` | `runtime.https_proxy` | sensitive proxy URL | omit override | agent launch, version heal | No |
| `LANG` | `runtime.locale` | locale | omit from inherited allowlist when absent | agent worktree | No |
| `MAIN_TIP` | `runtime.main_tip` | Git object ID | no main-tip exemption | pr size helper | No |
| `MISE_DATA_DIR` | `paths.mise_data` | directory | data root/mise | agent, pinned tools | No |
| `PATH` | `runtime.search_path` | search path | Default path from the OS or path for run tools | agent, `gh` shim | No |
| `PREK_SKIP` | `runtime.prek_skip` | nonempty hook skip list | absent | pre-push guard | No |
| `PR_AUTHOR` | `runtime.pr_author` | account identifier | no author exemption | pr size helper | No |
| `PYTEST_DEBUG_TEMPROOT` | `runtime.pytest_temp_root` | directory | run temp dir | agent run handoff | No |
| `PYTEST_XDIST_AUTO_NUM_WORKERS` | `runtime.pytest_workers` | integer | 4 on run host | agent run handoff | No |
| `PYTHONDONTWRITEBYTECODE` | Dropped (installer writes only) | 1 marker | child installer forces 1 | install command line | No |
| `PYTHONHOME` | Dropped (removed from child) | directory | unset for isolated install | install command line | No |
| `PYTHONPATH` | Dropped (removed from child) | search path | unset for isolated install | install command line | No |
| `SKIP` | `runtime.skip` | nonempty hook skip list | absent | pre-push guard | No |
| `SSH_AUTH_SOCK` | `runtime.ssh_auth_sock` | socket path | absent unless supplied | agent launch | Yes |
| `SSH_ORIGINAL_COMMAND` | `runtime.ssh_original_command` | command text | required for forced command without `argv` | agent ssh serve, `admin` audit | No |
| `SSL_CERT_FILE` | `runtime.ssl_cert_file` | CA bundle path | default trust roots | agent launch, version heal | No |
| `TBHBDEV_AGENT_RUN` | `runtime.agent_run` | nonempty marker | off | `gh`, pre-push guard | No |
| `TBHBDEV_BAZEL_COUNTS` | `runtime.bazel_counts` | path | no counts file | Bazel wrapper | No |
| `TBHBDEV_BAZEL_REAL` | `runtime.bazel_real` | executable path | required | Bazel wrapper | No |
| `TBHBDEV_IDENTITY_MODEL` | `runtime.identity_model` | model name | use detected model | identity hook | No |
| `TBHBDEV_REQUIRE_IDENTITY` | `runtime.require_identity` | 1 marker | off | identity hook | No |
| `TBHBDEV_RUN_LOG` | `runtime.run_log` | path | no run log | hook, pr, command-line tool | No |
| `TBHBDEV_RUN_NAME` | `runtime.run_name` | name | no named run | pre-push guard, `gh` shim | No |
| `TBHBDEV_RUN_STAMP_DIR` | `runtime.run_stamp_dir` | directory | no per-kind stamp | hook, command-line tool | No |
| `TBHBDEV_RUN_START_COMMIT` | `runtime.run_start_commit` | Git object ID | absent | pre-push guard | No |
| `TBHBDEV_RUN_START_REF` | `runtime.run_start_ref` | Git ref | absent | pre-push guard | No |
| `TBHBDEV_RUN_START_TIP` | `runtime.run_start_tip` | Git object ID | absent | pre-push guard | No |
| `TBHBDEV_RUN_STOP` | `runtime.run_stop` | JSON context | allow stop | agent stop hook | No |
| `TBHB_GH_AGENT` | `runtime.gh_agent` | nonempty marker | off | `gh` shim | No |
| `TBHB_GH_ROOT_SESSION` | `runtime.gh_root_session` | session ID | next session ID, or generate in agent-env | `gh` shim, agent-env | No |
| `TBHB_WORKTREE_APPLY` | `runtime.worktree_apply` | executable path | skip sweep | worktree sweep | No |
| `TBHB_WORKTREE_CLASSIFY` | `runtime.worktree_classify` | executable path | skip sweep | worktree sweep | No |
| `TMPDIR` | `runtime.temp_dir` | directory | OS temp dir, no guard expansion if unset | agent, script guard | No |
| `TMPPREFIX` | `runtime.shell_tmp_prefix` | path prefix | run temp dir/zsh | agent run handoff | No |
| `TMUX_PANE` | `runtime.tmux_pane` | pane ID | use worker context when eligible | agent launch | No |
| `ZDOTDIR` | `runtime.zdotdir` | directory | no extra protected shell directory | agent run | No |
| `_TBHB_AGENT_VERSION_HEAL` | Dropped (Python retry guard) | mismatch text | first attempt | agent driver | No |

The supplied 29-name grep includes the `PYTHONDONTWRITEBYTECODE` assignment. Python sets it in `install/cli_build.py`. Its presence here records the migration decision. Other child writes, such as `GIT_CONFIG_KEY_n` and `CLAUDE_CODE_OAUTH_TOKEN`, are launch outputs. The COLUMNS, MAIN_TIP and PR_AUTHOR rows cover reads in released shell code. A pass-through copy of an environment doesn't grant its arbitrary names config bindings.

The Python quota and identity code recognizes Codex, Antigravity, and factory run identifiers. Keep those purposes distinct from output selection. Activate a new output marker only with a captured presence/absence fixture from that harness. Tests for output precedence use non-sensitive marker names and synthetic values. [Output modes](C-output-and-errors.md)

Sources under `factory/cli/src/tbhbdev` include `gh_app/shim.py` (root IDs and markers), `identity/models.py` (detection), `identity/commit/policy.py` (hook constants), `agent/bundle/stamp.py` (run log), `agent/driver/launch.py` (lookup allowlist), `agent/run_host/{environment,command_line}.py` (handoff), `install/statusline/command.py` and `pull_request/size_gate_data/pr-size.sh`. [Schema and coverage test](D-environment.md)
