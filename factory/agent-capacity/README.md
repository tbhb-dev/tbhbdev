# agent-capacity

`agent-capacity` reads plan usage windows for Claude Code, Codex, and Antigravity from passive local sources and exports them as OpenTelemetry metrics. At startup, the registry includes the Claude status-line source and the Antigravity and Codex probe sources and adds the Codex rollout source when `--codex-home` or `CODEX_HOME` supplies a home directory. `--claude-transcripts` or `AGENT_CAPACITY_CLAUDE_TRANSCRIPTS` adds the Claude transcript source.

Supported platforms include Linux (amd64 and arm64) and macOS (arm64). The [Go module](go.mod) declares the project's dependencies.

```sh
bazelisk build //factory/agent-capacity/cmd/agent-capacity
bazelisk run //factory/agent-capacity/cmd/agent-capacity -- version
bazelisk run //factory/agent-capacity/cmd/agent-capacity -- serve --interval=60s --spool-dir=/path/to/spool
```

`serve` requires a spool directory through `--spool-dir` or `AGENT_CAPACITY_SPOOL_DIR`.

## Container image

The `ci` workflow builds the image for Linux amd64 and arm64 on every pull request. Build the Open Container Initiative (OCI) image layout locally with `bazelisk build -c opt //factory/agent-capacity/container:image_multiarch` without a container daemon.

The image contains one static Go binary with `cgo` off and uses a digest-pinned distroless static base with CA certificates for the exporter. Its entrypoint runs `agent-capacity serve`. It defaults to the non-root user `65532:65532`, `AGENT_CAPACITY_SPOOL_DIR=/spool`, and `CODEX_HOME=/codex`.

The binary target in `cmd/agent-capacity/BUILD.bazel` sets `pure = "on"`, which turns `cgo` off for every Bazel build of that binary, including builds outside the container image.

At runtime, mount the host spool at `/spool` and only the host Codex sessions folder at `/codex/sessions`, both read-only. Set the runtime user to the spool owner's numeric user and group IDs. Use `--user "$(id -u):$(id -g)"` when the current user is the spool owner. A mode-0700 spool requires its owner's user ID. Choose a nonzero user ID that also has read access to the sessions folder and its files. For user namespaces, map the runtime user ID to the host spool owner rather than choosing a fixed host user ID in the image.

Set the export destination only through the standard `OTEL_EXPORTER_OTLP_*` environment variables at runtime. The image contains no tokens, sign-in directory, or config directory. Keep those directories outside the mounts.

## Capacity sources

A capacity source is a subscription or an API with its own usage limits. Use an alias to identify it. The deprecated `--account`, `--claude-account`, and `--codex-account` flags still work and log a warning. Logs identify the alias in `source`.

- Claude Code reads captured `rate_limits` windows with vendor `anthropic` and source `claude_statusline`.
- Claude transcripts read local `rate_limit_event` lines with vendor `anthropic` and source `claude_transcript`.
- Antigravity reads the quota groups that `agent-capacity probe` captures, with vendor `google` and source `agy_statusline`.
- Codex reads probe snapshots with vendor `openai` and source `codex_probe`. It also reads rollout usage events when `--codex-home` or `CODEX_HOME` supplies a home directory, with vendor `openai` and source `codex_rollout`.

Claude status-line snapshots hold `five_hour` and `seven_day` windows with `used_percentage` and Unix seconds in `resets_at`, and missing or null windows contribute no metrics. `agent-capacity statusline --vendor=claude --source=work` stores the `rate_limits` object from the JSON that Claude Code pipes to it. It needs `--spool-dir` or `AGENT_CAPACITY_SPOOL_DIR`, and without one it doesn't store a snapshot. With otherwise valid arguments it logs `spool directory is required`, and with invalid arguments it logs `statusline capture failed`. It exits 0 in every case. It skips the write when the piped JSON has no `rate_limits` key, and it stores a `"rate_limits": null` value as null.

Each Antigravity bucket gives a `window` of `5h` or `weekly` (exported as `7d`), a `remaining_fraction` and a `reset_time`, with `agent.plan.bucket` set to `gemini` or `3p`. The source skips unknown buckets, and a snapshot without any known bucket is invalid.

The spool stores one file per vendor and capacity source alias, named `<vendor>-<alias>.json` with vendor `claude`, `agy` or `codex`, such as `claude-work.json` or `agy-work.json`. Each file stores the vendor, the alias, the source kind, the capture timestamp and a `data` object. For Antigravity, `data` is the `data` object inside the `command` object of the `agy` usage command's JSON output, which `agent-capacity probe` captures. An invalid snapshot affects only its own capacity source. The spool uses the existing `account` JSON key for the alias so older binaries can still read these files.

Claude status-line readings remain fresh through 10 minutes, and Antigravity readings through 30 minutes. Both then contribute metrics with freshness `carried` through 6 hours, and past 6 hours until the reset time for that reading, so a capacity source with no running session keeps its last value with a growing age. Readings with no later reset time contribute no metrics after 6 hours. Once the reset time of a reading has passed, `capacity.Observe` reads that window as 0 with freshness `reset`, whatever the age of the reading, so a capacity source with no activity after its window resets still counts as measured. Readings with a future or missing reset time keep their freshness, and rolling token readings keep theirs.

## Capture and serve

### Antigravity

Capture a quota snapshot and serve it from the same spool.

```sh
export AGENT_CAPACITY_SPOOL_DIR=/path/to/spool
agent-capacity probe --source=work
agent-capacity serve
```

The probe inherits the caller's environment. Run it as the OS account whose home holds the Antigravity configuration, with `agy` on `PATH`. It reads quota without spending it by running `agy -p "/usage" --output-format json --print-timeout 100s`.

On `SUCCESS`, the probe stores `command.data` from the output. A failed command or any other status yields exit 1. Run the probe every 15 minutes to refresh the reading.

### Codex

As the OS user that runs Codex, run `agent-capacity probe --vendor=codex --source=work --spool-dir=/path/to/spool`. Codex's probe starts `codex app-server` on standard input and output and reads `account/rateLimits/read` with a 30-second timeout. Only the rate limits go into `codex-work.json`. The probe leaves authentication files untouched and keeps server output out of the logs. With `serve --spool-dir`, each snapshot exports with its capacity source alias and a window of `7d` for 10080 minutes or `5h` otherwise. Omitting `--vendor` selects `agy`.

### Claude

Select the Claude capacity source through `CLAUDE_CONFIG_DIR` or `HOME`, then run `agent-capacity probe --vendor=claude --source=work --events-file=/path/to/events.jsonl`. This runs a one-turn Haiku prompt with a two-minute timeout. The output file holds only `rate_limit_event` lines, and a failure or empty result leaves the previous file in place. Give the file to `agent-capacity serve --claude-transcripts=/path/to/events.jsonl --claude-source=work`.

A 15-minute host timer can run the Claude probe under the OS user's login without a running Claude Code session. When the timer stops, the series ends after the last reading is over 6 hours old and its window has reset.

### Source kinds

Set `--source-kind=api` on `statusline` or `probe` to record API capacity. Readings default to `subscription`.

The Claude probe records the kind in each event in its output file. Set `--claude-source-kind` on `serve` to override the recorded kind or label Claude transcripts without one. Use `--codex-source-kind=api` for Codex rollouts from API capacity.

Gauges include `agent.capacity.kind`, the vendor, and the input format. Dashboards and alerts can use `agent.account` to select the alias. Antigravity readings add `agent.plan.bucket`.

## Claude transcripts

Pass a comma separated list of files or directories to `serve --claude-transcripts=/path/to/events.jsonl,/path/to/transcripts --claude-source=work`. `AGENT_CAPACITY_CLAUDE_TRANSCRIPTS` supplies the same list when the flag is absent. The alias defaults to `primary`. Give `--claude-source` an absolute path instead, and each read takes the alias from the first line of that file, so a login switch that rewrites the file changes the label with no service file edit. In login file mode, the source skips rate-limit events and token usage from before the file's last change. A missing file or one that holds anything but an alias means that read doesn't report transcript readings. Directory paths select immediate regular `*.jsonl` and `*.ndjson` files. With no matching files at the top level, the source treats the directory as a Claude `projects` root and reads one level down (`<project>/*.jsonl`, plus `<project>/<session>/subagents`). The source opens for reading without network access or credentials.

Tests verify synthetic JSON lines with `type: rate_limit_event` and `rate_limit_info.unifiedWindows.five_hour` or `seven_day`. Windows contain a `utilization` ratio from 0 to 1, a status and `resetsAt` or `reset_time` as Unix seconds or a timestamp such as `2026-01-02T03:04:05Z`. Window keys supply the window type. Missing or null fields contribute no window. Parsing discards all other payload fields and never logs line content. It skips malformed lines and unreadable files independently.

Named paths follow symlinks, and directory entries don't follow symlinks or recurse into subdirectories.

To find rate readings, each collection skips files with modification times older than 7 days. It reads at most the last 8 MiB per remaining file and skips lines longer than 64 KiB, excluding the newline. A tail that starts inside a line skips that first fragment. Collection selects the newest valid event per alias and window. Later input replaces earlier input with equal timestamps. Age comes from the line's `timestamp` as Unix seconds or a timestamp such as `2026-01-02T03:04:05Z`, or the file modification time when the timestamp has no value. The source rejects events with timestamps more than 5 minutes ahead of the collection clock, including timestamps from file modification times. Readings remain fresh through 10 minutes, then carried. A reading stops contributing metrics once its reset time has passed and the reading is more than 6 hours old. The source skips a window with a reset time at or before the collection time, so a later read replaces that window with rolling token totals.

Claude Code headless `--output-format stream-json`: reported, not verified here. Fixtures establish parser support only. Tests don't verify event emission by any Claude output mode.

## Tokens by model

The gauge `agent.capacity.window.tokens` becomes `agent_capacity_window_tokens` in Prometheus.

It adds `model` and `token_type` (`input`, `output`, `cache_read`, `cache_write`) to the existing `agent.account`, `agent.plan.vendor`, `agent.plan.window`, `agent.capacity.source`, `agent.capacity.kind` and `agent.capacity.freshness` labels (Prometheus replaces dots with `_`). Values total usage by the assistant in the configured Claude transcript files. The window starts 5 hours or 7 days before the latest valid reset time and ends at collection time or the reset, whichever comes first. Both endpoints are inclusive. Token scans of a directory also read the subagent transcripts at `<session>/subagents/*.jsonl`, so Task and Agent runs count toward their models. For each `message.id`, the scan keeps the usage with the latest timestamp and breaks ties by taking the last input. A Claude window with no unexpired rate-limit event gets a rolling window that ends at collection time, with token series only and no plan series, and only when the transcripts hold usage for it. Token series follow the reading's freshness and expiry.

Claude token scans keep an in-memory index between collections. For each transcript file, the index stores parsed usage, the read offset, and samples from the start and end of the bytes it read. Each collection reads newly appended bytes up to 512 MiB. If a file shrinks or a process replaces or rewrites it, the next read starts at the beginning. The index drops files and records older than 8 days and stops counting a transcript when it leaves the listing. The exporter skips windows that start before the 8-day cutoff. It waits to emit Claude token series until the directory listing succeeds and the index has read every transcript to its end. On hosts with gigabytes of transcripts, the first scan can take minutes to catch up.

### Codex rollout totals

Codex rollout readings also supply token totals, using the reset from the same reading. The model comes from `turn_context.payload.model`, with `session_meta.payload.model` as a fallback. Each session's `event_msg` / `token_count` cumulative `info.total_token_usage` contributes differences between successive samples, attributed to the current model. A session starting within the window includes its first sample. For a session that began before the window, the first sample at or after the start establishes a baseline. The total begins with the difference between that sample and the next one. This omits usage between the window start and that first sample. The exporter subtracts cached input and reported cache writes from `input_tokens`. It exports these counts as `cache_read` and `cache_write`, with writes defaulting to zero. The exporter takes `output_tokens` as reported because it already includes reasoning tokens. It skips usage after collection time and windows without a reset.

Codex scans complete files with modification times at or after the window start. Both windows share a 64 MiB budget per collection, separate from the rate-reading tails, and the scan starts with the `5h` window. It reads every matching `sessions/YYYY/MM/DD/rollout-*.jsonl` path once per window. Rate readings still use five tails. Both Claude and Codex scans parse lines up to 32 MiB and skip longer lines. If a Codex file exceeds the remaining budget or a read fails, the scan discards that window's token sum. It can still export a window that fits. During collection, the parsers keep event type, model, timestamp, usage counts, and Claude message IDs. Message content stays in the transcript files.

## Session runner

The session runner starts Claude Code with a fixed deny list of tools and the `dontAsk` permission mode. Each launch first checks the Claude settings file. A file passes only with the rendered keys, the rendered `allow` list and status line command, and every refused tool in `deny`, with `padding` left unchecked. Extra `deny` entries pass, because they only restrict more. This floor guards against a stale or mis-rendered file and doesn't defend against a hostile writer. Since the deny list is a snapshot of tool names and `mcp__*` wildcard support in `deny` and the vendor's permission precedence are unverified, `dontAsk` is the real control. Codex's config isn't checked, and it has no tool deny list. The runner starts `codex exec` with `--sandbox read-only` and the `never` approval policy, and those flags are the control.

A Claude run and `session render-settings` require `--exporter`, the absolute path of the agent-capacity binary that the status line runs. `--binary` names only the vendor binary. A Claude run without `--exporter` refuses to start with exit 1, while a relative path or a missing identity exits 2.

Cancelling a login signals the login child and then stops its descendants. The runner lists descendants for as long as the login child runs, with a last listing before the signal. Descendants of a login child that fails on its own get the same cleanup, and the runner skips a descendant if the kernel reports a different start time for its process ID. Because the child shares the caller's terminal, it can't have its own process group, and anything it starts after the last listing keeps running. Session children do run in their own group. For those, the runner lists descendants of the child and of every descendant it already recorded, with `ps -A` runs every tenth of a second for the first two seconds and then every half second, which settles at two `ps -A` forks per second for each child, and, once the child ends on its own or on a stop, stops each one that still shows its recorded start time. Start times come from the kernel, to the microsecond on macOS and to the clock tick on Linux. A reused process ID shows another start time and stays alone. A stop during that cleanup waits for it. Between two listings, a descendant can start and leave the group unseen.

## Export configuration

`--interval` sets the source read interval, which defaults to 60 seconds. Control the SDK export interval through `OTEL_METRIC_EXPORT_INTERVAL`. A process interrupt or termination signal flushes pending metrics and shuts down.

Set `OTEL_EXPORTER_OTLP_ENDPOINT` for both signals, or set `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT` and `OTEL_EXPORTER_OTLP_METRICS_ENDPOINT` for individual signals. Agent capacity falls back to the shared telemetry endpoint when the SDK has no configured endpoint. Shared endpoint discovery uses `TBHB_TELEMETRY_ENDPOINT`, then Claude Code managed and user settings. Discovered destinations beyond loopback require `TBHB_TELEMETRY_ALLOW_HOSTS`.

Each signal uses its own protocol setting first, then `OTEL_EXPORTER_OTLP_PROTOCOL`, then `http/protobuf`. Supported protocols are `grpc` and `http/protobuf`. Set `OTEL_EXPORTER_OTLP_HEADERS` or its signal-specific forms to configure headers.

`OTEL_SERVICE_NAME` overrides the default service name, `agent-capacity`. `OTEL_RESOURCE_ATTRIBUTES` supplies resource attributes. Capacity source aliases must match `^[a-z0-9][a-z0-9_-]{0,31}$`.
