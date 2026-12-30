---
description: Environment variable bindings, defaults, owners, secret flags, and planned ports generated from the schema registry.
generated:
  - role: generated
    harness: claude-code:2.1.330
    model: anthropic:claude-opus-5-6
    effort: high
    surface: sdk-cli
    session: sha-256-64:0c2c05b30fa7e5bb
    at: "2026-12-30T00:41:30Z"
status: stable
tags: [config, environment]
title: Environment reference
type: Reference
---

# Environment reference

<!-- cspell:words tracestate -->

[The environment registry](../../schemas/environment.cue) generates this reference. Each row records the variable name, its configuration key or disposition, kind, type, absent behavior, owner, allowed layers, secret-reference status, and port status.

## Settings and loader controls

| Variable | Go key or disposition | Kind | Type | Default when absent | Owning command | Layers | Secret ref | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `AI_AGENT` | `output.ai_agent` | `setting` | nonempty marker | off | result leaves | `environment` | No | planned |
| `CLAUDECODE` | `output.claudecode` | `setting` | nonempty marker | off | result leaves, `gh` shim | `environment` | No | active |
| `GH_CONFIG_DIR` | `runtime.gh_config_dir` | `runtime` | credential directory | `gh` discovery or run-local directory | agent, `gh` guard | `environment` | Yes | active |
| `GH_ENTERPRISE_TOKEN` | `Dropped (filtered)` | `dropped` | sensitive token | unset | repo bootstrap | none | No (raw) | dropped |
| `GH_HOST` | `Dropped (filtered)` | `dropped` | host | unset | repo bootstrap | none | No | dropped |
| `GH_REPO` | `github.repo` | `setting` | repository selector | discover from Git | pr | `environment` | No | active |
| `GH_TOKEN` | `runtime.github_token` | `runtime` | sensitive token | issues App credential for issue writes | issue write, release draft | `environment` | No (raw) | active |
| `GITHUB_ACTIONS` | `runtime.github_actions` | `runtime` | literal true marker | off | issue write | `environment` | No | active |
| `GITHUB_ENTERPRISE_TOKEN` | `Dropped (filtered)` | `dropped` | sensitive token | unset | repo bootstrap | none | No (raw) | dropped |
| `GITHUB_TOKEN` | `Dropped (filtered)` | `dropped` | sensitive token | unset | repo bootstrap, issue write | none | No (raw) | dropped |
| `GIT_COMMON_DIR` | `Ignored by discovery` | `ignored` | path | walk from `cwd` | `factory/config/load` | none | No | active |
| `GIT_DIR` | `Ignored by discovery` | `ignored` | path | walk from `cwd` | `factory/config/load` | none | No | active |
| `GIT_WORK_TREE` | `Ignored by discovery` | `ignored` | path | walk from `cwd` | `factory/config/load` | none | No | active |
| `HOME` | `paths.home` | `path` | directory | OS account home | `factory/config/load` | `environment` | No | active |
| `NO_COLOR` | `output.no_color` | `setting` | nonempty marker | off | result leaves | `environment` | No | planned |
| `OP_CONNECT_HOST` | `runtime.op_connect_host` | `runtime` | URL | unset | op guard | `environment` | No | active |
| `OP_CONNECT_TOKEN` | `runtime.op_connect_token` | `runtime` | sensitive token presence | absent | op guard | `environment` | No (raw) | active |
| `OP_SERVICE_ACCOUNT_TOKEN` | `runtime.op_service_account_token` | `runtime` | sensitive token presence | absent | op guard | `environment` | No (raw) | active <!-- gitleaks:allow --> |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | `telemetry.endpoint` | `setting` | URL | run fallback, then managed/user discovery | agent, instrumented commands | `environment` | No | active |
| `OTEL_RESOURCE_ATTRIBUTES` | `runtime.resource_attributes` | `runtime` | comma-separated key=value pairs | empty map | agent, Bazel wrapper | `environment` | No | active |
| `OTEL_SDK_DISABLED` | `telemetry.disabled` | `setting` | boolean | false | instrumented commands | `environment` | No | active |
| `PGDATABASE` | `analytics.database` | `setting` | text | analytics | `factory/config/load` | `defaults`, `system`, `user`, `local`, `worktree`, `environment` | No | active |
| `PGHOST` | `analytics.host` | `setting` | host | localhost | `factory/config/load` | `defaults`, `system`, `user`, `local`, `worktree`, `environment` | No | active |
| `PGPORT` | `analytics.port` | `setting` | integer | 5432 | `factory/config/load` | `defaults`, `system`, `user`, `local`, `worktree`, `environment` | No | active |
| `PGUSER` | `analytics.user` | `setting` | text | `analytics_owner` | `factory/config/load` | `defaults`, `system`, `user`, `local`, `worktree`, `environment` | No | active |
| `TBHBDEV_AUDIT_LOG` | `issue.audit_log` | `setting` | path | ~/.local/state/tbhb/content-audit.jsonl | issue | `environment` | No | active |
| `TBHBDEV_CONFIG` | `load.file` | `loader_control` | path | discover five files | `factory/config/load` | `environment` | No | active |
| `TBHBDEV_EVENT_GATEWAY` | `issue.event_gateway` | `setting` | URL | no gateway refresh | issue | `environment` | No | active |
| `TBHBDEV_EVENT_GATEWAY_TOKEN` | `issue.event_gateway_token` | `setting` | sensitive token | unset | issue | `environment` | No (raw) | active |
| `TBHBDEV_GITHUB_TIMEOUT` | `cli.github_timeout` | `setting` | duration | `30s` | repo view | `defaults`, `system`, `user`, `repository`, `local`, `worktree`, `environment`, `flags` | No | active |
| `TBHBDEV_ISSUE_JOURNAL` | `issue.journal` | `setting` | directory | cache root/tbhb/issue-journal | issue | `environment` | No | active |
| `TBHBDEV_ISSUE_SNAPSHOT` | `issue.snapshot` | `setting` | path | .tbhbdev/issue-snapshot.sqlite3 | issue | `environment` | No | active |
| `TBHBDEV_ISSUE_STORE` | `issue.store` | `setting` | path | checkout-local defaults for snapshots and issue writes | issue | `environment` | No | active |
| `TBHBDEV_LOKI_URL` | `loop.loki_url` | `setting` | URL | required to query | session-archive | `environment` | No | active |
| `TBHBDEV_NO_USER_CONFIG` | `load.no_user_config` | `loader_control` | boolean | false | `factory/config/load` | `environment`, `flags` | No | active |
| `TBHBDEV_OUTPUT` | `output.format` | `setting` | enum human/plain/json | agent or terminal detection | result leaves | `environment`, `flags` | No | planned |
| `TBHBDEV_PLAN_ISSUE_CHECK_EVENTS` | `issue.plan_check_events` | `setting` | literal `1` marker | automated Plan checks off | issue check | `environment` | No | active |
| `TBHBDEV_PLAN_SNAPSHOT_EVENTS` | `issue.plan_snapshot_events` | `setting` | literal `1` marker | Plan refresh off | issue refresh, issue list | `environment` | No | active |
| `TBHBDEV_SNAPSHOT_CREDENTIAL` | `issue.snapshot_credential` | `setting` | text | default | issue | `environment` | No | active |
| `TBHBDEV_SNAPSHOT_READER` | `issue.snapshot_reader` | `setting` | text | default | issue | `environment` | No | active |
| `TBHBDEV_TEST_TOKEN` | `Dropped (test override)` | `dropped` | sensitive token | platform credential store | Connect consumers | none | No (raw) | dropped |
| `TBHB_MIMIR_URL` | `agent.mimir_url` | `setting` | URL | required for usage query | agent launch | `environment` | No | active |
| `TBHB_RUN_ID` | `runtime.run_id` | `runtime` | run ID | absent (refusal log uses `_none`) | agent, refusal hooks | `environment` | No | active |
| `TBHB_TELEMETRY_ALLOW_HOSTS` | `telemetry.allow_hosts` | `setting` | host list | managed/user discovery, then loopback rule | agent, instrumented commands | `environment` | No | active |
| `TBHB_TELEMETRY_ENDPOINT` | `telemetry.fallback_endpoint` | `setting` | URL | no run override | agent, instrumented commands | `environment` | No | active |
| `TERM` | `output.term` | `setting` | terminal type | no dumb-terminal override | result leaves | `environment` | No | planned |
| `TRACEPARENT` | `runtime.traceparent` | `runtime` | W3C trace parent | start a trace | agent, instrumented commands | `environment` | No | planned |
| `TRACESTATE` | `runtime.tracestate` | `runtime` | W3C trace state | absent | instrumented commands | `environment` | No | planned |
| `XDG_CACHE_HOME` | `paths.cache_home` | `path` | absolute directory | ~/.cache | issue | `environment` | No | active |
| `XDG_CONFIG_DIRS` | `paths.system_config_dirs` | `path` | colon-separated paths | /etc/xdg | `factory/config/load` | `environment` | No | active |
| `XDG_CONFIG_HOME` | `paths.config_home` | `path` | absolute directory | .config under home | `factory/config/load` | `environment` | No | active |
| `XDG_DATA_HOME` | `paths.data_home` | `path` | absolute directory | ~/.local/share | install, `gh` | `environment` | No | active |
| `XDG_STATE_HOME` | `paths.state_home` | `path` | absolute directory | ~/.local/state | agent, `gh`, identity | `environment` | No | active |

## Run and harness environment

| Variable | Go key or disposition | Kind | Type | Default when absent | Owning command | Layers | Secret ref | Status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `ANTIGRAVITY_APP_DATA_DIR` | `runtime.antigravity_data` | `runtime` | directory | search recorded brain and default under ~/.gemini/antigravity-cli | identity | `environment` | No | active |
| `ANTIGRAVITY_CONVERSATION_ID` | `runtime.antigravity_conversation` | `runtime` | conversation ID | absent | identity, `gh` shim | `environment` | No | active |
| `ANTIGRAVITY_LS_VERSION` | `runtime.antigravity_version` | `runtime` | version | unknown | identity | `environment` | No | active |
| `CLAUDE_CODE_ENTRYPOINT` | `runtime.claude_entrypoint` | `runtime` | surface name | unknown | identity | `environment` | No | active |
| `CLAUDE_CODE_EXECPATH` | `runtime.claude_execpath` | `runtime` | executable path | unknown version | identity | `environment` | No | active |
| `CLAUDE_CODE_SESSION_ID` | `runtime.claude_session` | `runtime` | session ID | absent | agent launch, identity, `gh` shim | `environment` | No | active |
| `CLAUDE_CODE_TMPDIR` | `runtime.claude_tmpdir` | `runtime` | directory | run temp dir | agent run handoff | `environment` | No | active |
| `CLAUDE_CONFIG_DIR` | `paths.claude_config` | `path` | directory | .claude under home | install, identity, telemetry | `environment` | No | active |
| `CLAUDE_EFFORT` | `runtime.claude_effort` | `runtime` | effort name | root session record | identity | `environment` | No | active |
| `CLAUDE_ENV_FILE` | `runtime.claude_env_file` | `runtime` | path | skip session export | install hook | `environment` | No | active |
| `CLAUDE_PROJECT_DIR` | `runtime.claude_project_dir` | `runtime` | directory | absent | identity | `environment` | No | active |
| `CODEX_HOME` | `paths.codex_home` | `path` | directory | .codex under home | install, identity, `gh` shim | `environment` | No | active |
| `CODEX_SESSION_ID` | `runtime.codex_session` | `runtime` | session ID | absent | identity, `gh` shim | `environment` | No | active |
| `CODEX_THREAD_ID` | `runtime.codex_thread` | `runtime` | thread ID | raw session ID for attribution | identity, `gh` shim | `environment` | No | active |
| `CODEX_VERSION` | `runtime.codex_version` | `runtime` | version | unknown | identity | `environment` | No | active |
| `COLUMNS` | `runtime.columns` | `runtime` | integer | tmux pane width or 80 | installed status line | `environment` | No | planned |
| `DOCKER_CONFIG` | `runtime.docker_config` | `runtime` | credential directory | run temp dir/docker | agent run handoff | `environment` | Yes | active |
| `GIT_COMMITTER_EMAIL` | `runtime.committer_email` | `runtime` | email | consult Git identity | `gh` shim, pre-push guard | `environment` | No | active |
| `GIT_SSL_CAINFO` | `runtime.git_ssl_cainfo` | `runtime` | CA bundle path | Git trust defaults | agent launch, version heal | `environment` | No | active |
| `GIT_TRACE2_EVENT` | `runtime.git_trace2_event` | `runtime` | trace path | no Git event trace | agent launch | `environment` | No | active |
| `HTTPS_PROXY` | `runtime.https_proxy` | `runtime` | sensitive proxy URL | omit override | agent launch, version heal | `environment` | No (raw) | active |
| `LANG` | `runtime.locale` | `runtime` | locale | omit from inherited allowlist when absent | agent worktree | `environment` | No | active |
| `MAIN_TIP` | `runtime.main_tip` | `runtime` | Git object ID | no main-tip exemption | pr size helper | `environment` | No | planned |
| `MISE_DATA_DIR` | `paths.mise_data` | `path` | directory | data root/mise | agent, pinned tools | `environment` | No | active |
| `PATH` | `runtime.search_path` | `runtime` | search path | Default path from the OS or path for run tools | agent, `gh` shim | `environment` | No | active |
| `PREK_SKIP` | `runtime.prek_skip` | `runtime` | nonempty hook skip list | absent | pre-push guard | `environment` | No | active |
| `PR_AUTHOR` | `runtime.pr_author` | `runtime` | account identifier | no author exemption | pr size helper | `environment` | No | planned |
| `PR_SIZE_EXEMPT` | `runtime.pr_size_exempt` | `runtime` | colon-separated Git attribute patterns | Actions variable of the repository, over the size limit | pr size helper, `pr check`, `pr create`, agent stop hook | `environment` | No | active |
| `PYTEST_DEBUG_TEMPROOT` | `runtime.pytest_temp_root` | `runtime` | directory | run temp dir | agent run handoff | `environment` | No | active |
| `PYTEST_XDIST_AUTO_NUM_WORKERS` | `runtime.pytest_workers` | `runtime` | integer | 4 on run host | agent run handoff | `environment` | No | active |
| `PYTHONDONTWRITEBYTECODE` | `Dropped (installer writes only)` | `dropped` | 1 marker | child installer forces 1 | install command line | none | No | planned |
| `PYTHONHOME` | `Dropped (removed from child)` | `dropped` | directory | unset for isolated install | install command line | none | No | planned |
| `PYTHONPATH` | `Dropped (removed from child)` | `dropped` | search path | unset for isolated install | install command line | none | No | planned |
| `SKIP` | `runtime.skip` | `runtime` | nonempty hook skip list | absent | pre-push guard | `environment` | No | active |
| `SSH_AUTH_SOCK` | `runtime.ssh_auth_sock` | `runtime` | socket path | absent unless supplied | agent launch | `environment` | Yes | planned |
| `SSH_ORIGINAL_COMMAND` | `runtime.ssh_original_command` | `runtime` | command text | required for forced command without `argv` | agent ssh serve, `admin` audit | `environment` | No | active |
| `SSL_CERT_FILE` | `runtime.ssl_cert_file` | `runtime` | CA bundle path | default trust roots | agent launch, version heal | `environment` | No | active |
| `TBHBDEV_AGENT_RUN` | `runtime.agent_run` | `runtime` | nonempty marker | off | `gh`, pre-push guard | `environment` | No | active |
| `TBHBDEV_BAZEL_COUNTS` | `runtime.bazel_counts` | `runtime` | path | no counts file | Bazel wrapper | `environment` | No | active |
| `TBHBDEV_BAZEL_REAL` | `runtime.bazel_real` | `runtime` | executable path | required | Bazel wrapper | `environment` | No | active |
| `TBHBDEV_CLI_BUNDLE_SECONDS` | `runtime.cli_bundle_seconds` | `runtime` | seconds | unavailable | agent run handoff | `environment` | No | active |
| `TBHBDEV_IDENTITY_MODEL` | `runtime.identity_model` | `runtime` | model name | use detected model | identity hook | `environment` | No | active |
| `TBHBDEV_ISSUE` | `runtime.issue` | `runtime` | qualified issue reference | no issue trailer unless passed by flag | pr create | `environment` | No | active |
| `TBHBDEV_REQUIRE_IDENTITY` | `runtime.require_identity` | `runtime` | 1 marker | off | identity hook | `environment` | No | active |
| `TBHBDEV_RUN_LOG` | `runtime.run_log` | `runtime` | path | no run log | hook, pr, command-line tool | `environment` | No | active |
| `TBHBDEV_RUN_NAME` | `runtime.run_name` | `runtime` | name | no named run | pre-push guard, `gh` shim | `environment` | No | active |
| `TBHBDEV_RUN_STAMP_DIR` | `runtime.run_stamp_dir` | `runtime` | directory | no per-kind stamp | hook, command-line tool | `environment` | No | active |
| `TBHBDEV_RUN_START_COMMIT` | `runtime.run_start_commit` | `runtime` | Git object ID | absent | pre-push guard | `environment` | No | active |
| `TBHBDEV_RUN_START_REF` | `runtime.run_start_ref` | `runtime` | Git ref | absent | pre-push guard | `environment` | No | active |
| `TBHBDEV_RUN_START_TIP` | `runtime.run_start_tip` | `runtime` | Git object ID | absent | pre-push guard | `environment` | No | active |
| `TBHBDEV_RUN_STOP` | `runtime.run_stop` | `runtime` | JSON context | allow stop | agent stop hook | `environment` | No | active |
| `TBHB_GH_AGENT` | `runtime.gh_agent` | `runtime` | nonempty marker | off | `gh` shim | `environment` | No | active |
| `TBHB_GH_ROOT_SESSION` | `runtime.gh_root_session` | `runtime` | session ID | next session ID, or generate in agent-env | `gh` shim, agent-env | `environment` | No | active |
| `TBHB_HARNESS_VERSION` | `runtime.harness_version` | `runtime` | version | unknown | identity | `environment` | No | active |
| `TBHB_WORKTREE_APPLY` | `runtime.worktree_apply` | `runtime` | executable path | skip sweep | worktree sweep | `environment` | No | active |
| `TBHB_WORKTREE_CLASSIFY` | `runtime.worktree_classify` | `runtime` | executable path | skip sweep | worktree sweep | `environment` | No | active |
| `TMPDIR` | `runtime.temp_dir` | `runtime` | directory | OS temp dir, no guard expansion if unset | agent, script guard | `environment` | No | active |
| `TMPPREFIX` | `runtime.shell_tmp_prefix` | `runtime` | path prefix | run temp dir/zsh | agent run handoff | `environment` | No | active |
| `TMUX_PANE` | `runtime.tmux_pane` | `runtime` | pane ID | use worker context or session ID | agent launch | `environment` | No | active |
| `ZDOTDIR` | `runtime.zdotdir` | `runtime` | directory | no extra protected shell directory | agent run | `environment` | No | active |
| `_TBHB_AGENT_VERSION_HEAL` | `Dropped (Python retry guard)` | `dropped` | mismatch text | first attempt | agent driver | none | No | dropped |
