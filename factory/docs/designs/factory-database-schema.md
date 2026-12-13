---
type: Design Draft
title: Factory database schema
description: First migration schema, keys, indexes, and JSON Lines backfill plan for the factory database on shared Postgres.
tags: [postgres, schema, migration, factory, design]
status: draft
owner: tools
updated: "2026-12-06"
decisions_open: 0
---

<!-- SPDX-License-Identifier: Apache-2.0 -->
<!-- Copyright Tony Burns -->

# Factory database schema

| Status | Owner | Updated | Needs from tbhb |
| --- | --- | --- | --- |
| Draft | tools | 2026-12-06 | Nothing |

## Summary

Factory command-line tools and host supervisors persist operational records as local JSON Lines (`.jsonl`) files under X Desktop Group (XDG) state directories. Cross-host queries, joins between run outcomes and GitHub writes, and centralized retention all require manual file collection.

This design specifies the first PostgreSQL migration (`0001_initial.sql`) for the `factory` database on the shared Postgres instance. It defines six tables across two schemas (`meta` and `factory`), their primary keys, uniqueness constraints, and indexes, along with an idempotent backfill and dual-write transition from existing JSON Lines logs.

## Decisions for tbhb

None.

## Already decided

These design choices follow the existing `tbhbdev analytics` PostgreSQL conventions (`0001_initial.sql` and role grants), and tools or ops can revise them before or after the first migration:

- **D1: separate `meta` and `factory` schemas.** `meta` holds migration and loader state (`meta.migration` and `meta.load`), while `factory` holds domain tables. Reversible in `0001_initial.sql` before first deploy.
- **D2: natural keys for idempotent backfill, surrogate identities where order matters.** `agent_run` keys on `(host, run)` with last-line-wins updates. `admin_audit_event` uses a monotonic `seq` identity plus `UNIQUE (id, phase)` to preserve the Secure Hash Algorithm (SHA) 256 `prev` hash chain. Append-only write logs use `id bigint GENERATED ALWAYS AS IDENTITY` plus a `(source_host, source_file, byte_offset)` uniqueness key so re-running the loader never duplicates rows.
- **D3: local hash-chained audit remains fail-closed primary during transition.** `tbhbdev admin` continues writing its local `calls.jsonl` (and sending `segment-N.jsonl` off-host) before any network or credential call, so a database outage never weakens or blocks fail-closed auditing.
- **D4: JavaScript Object Notation Binary (JSONB) for nested telemetry payloads.** `usage`, `bazel`, `phase_seconds`, `published`, `ended_for` on `agent_run`, and `changed` on `repo_bootstrap_event` stay `jsonb` so schema evolution in command-line telemetry doesn't require Data Definition Language (DDL) migrations.

## Proposal

The `factory` database contains two schemas: `meta` (migration tracking and file-offset checkpoints) and `factory` (operational records).

| Schema | Table | Source log | Purpose |
| --- | --- | --- | --- |
| `meta` | `meta.migration` | None | Applied migration versions and timestamps |
| `meta` | `meta.load` | None | Per-host, per-file byte-offset checkpoints for backfill |
| `factory` | `factory.agent_run` | `index.jsonl` | Latest state and outcome per `(host, run)` |
| `factory` | `factory.admin_audit_event` | `calls.jsonl`, `segment-*.jsonl` | Hash-chained `before` and `after` records for `tbhbdev admin` |
| `factory` | `factory.content_audit_event` | `content-audit.jsonl` | Audit log for issue and project writes |
| `factory` | `factory.repo_bootstrap_event` | `repo-bootstrap.jsonl` | Repository creation and settings drift log |
| `factory` | `factory.merge_write_event` | `merge-writes.jsonl` | Merge-queue write ledger |
| `factory` | `factory.bypass_merge_event` | `bypass-merges.jsonl` | Bypass-merge intent and outcome audit log |

### Out of scope for the first migration

- **Opened pull request ledger (`opened/<root hex>.json`):** per-session JSON read offline by local guards without network access. It stays file-backed.
- **Raw harness transcripts and capacity probes:** external Claude and Codex session logs and `agent-capacity` probe outputs remain on host or object storage.
- **`factory/metrics` state:** uses its own embedded `bbolt` store.

## How it works

### Schema definitions (`0001_initial.sql`)

#### 1. `meta` tables

```sql
CREATE SCHEMA meta;
CREATE SCHEMA factory;

CREATE TABLE meta.migration (
  version integer PRIMARY KEY,
  applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE meta.load (
  source text NOT NULL,
  host text NOT NULL,
  file text NOT NULL,
  byte_offset bigint NOT NULL CHECK (byte_offset >= 0),
  loaded_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (source, host, file)
);
```

#### 2. `factory.agent_run` (from `index.jsonl`)

`runfiles.latest()` reduces `index.jsonl` by keeping the last line per `run` on a host (`running` at start, `ended` at completion or sweep, plus `cleaned` and `kept` updates). `factory.agent_run` stores the reduced current row per `(host, run)`.

```sql
CREATE TABLE factory.agent_run (
  host text NOT NULL,
  run text NOT NULL,
  source_byte_offset bigint NOT NULL CHECK (source_byte_offset >= 0),
  index_v integer NOT NULL,
  request_v integer NOT NULL,
  kind text NOT NULL,
  harness text NOT NULL,
  model text NOT NULL,
  account text NOT NULL,
  repo text NOT NULL,
  run_class text,
  variant text,
  profile text,
  effort text,
  reason text,
  role text,
  unsandboxed boolean NOT NULL DEFAULT false,
  authorized_by text,
  worktree text,
  claude_profile text,
  trace_id text,
  state text NOT NULL CHECK (state IN ('running', 'ended')),
  started timestamptz NOT NULL,
  ended timestamptz,
  exit_code integer,
  cleaned timestamptz,
  kept boolean NOT NULL DEFAULT false,
  end_reason text,
  ended_for jsonb,
  usage jsonb,
  bazel jsonb,
  phase_seconds jsonb,
  published jsonb,
  error_tail text[],
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (host, run)
);

CREATE INDEX agent_run_repo_started_idx
  ON factory.agent_run (repo, started DESC);

CREATE INDEX agent_run_state_started_idx
  ON factory.agent_run (state, started DESC);

CREATE INDEX agent_run_ended_idx
  ON factory.agent_run (ended DESC)
  WHERE ended IS NOT NULL;

CREATE INDEX agent_run_trace_id_idx
  ON factory.agent_run (trace_id)
  WHERE trace_id IS NOT NULL;
```

- **Keys:** `PRIMARY KEY (host, run)` matches the archive key (`<host>/<run>`). `source_byte_offset` stores the starting byte of the accepted line for that row so the loader can preserve file order on replay.
- **Indexes:** support run history by repository (`repo, started DESC`) and active or running sweep queries (`state, started DESC`). Separate partial indexes cover recent completions (`ended DESC`) and OpenTelemetry trace lookup (`trace_id`).

#### 3. `factory.admin_audit_event` (from `calls.jsonl` and `segment-*.jsonl`)

Each `tbhbdev admin` call writes a `before` record and, when executed, an `after` record sharing the same 32-hex `id`, chained via SHA-256 `prev`.

```sql
CREATE TABLE factory.admin_audit_event (
  seq bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_host text NOT NULL,
  source_file text NOT NULL,
  byte_offset bigint NOT NULL,
  id text NOT NULL,
  phase text NOT NULL CHECK (phase IN ('before', 'after')),
  time timestamptz NOT NULL,
  uid integer NOT NULL,
  reason text NOT NULL,
  method text NOT NULL,
  path text NOT NULL,
  decision text NOT NULL CHECK (decision IN ('allow', 'refuse')),
  code text,
  status integer,
  body_sha256 text NOT NULL,
  prev text NOT NULL,
  loaded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (id, phase),
  UNIQUE (source_host, source_file, byte_offset)
);

CREATE INDEX admin_audit_event_time_idx
  ON factory.admin_audit_event (time DESC);

CREATE INDEX admin_audit_event_decision_code_time_idx
  ON factory.admin_audit_event (decision, code, time DESC);

CREATE INDEX admin_audit_event_path_time_idx
  ON factory.admin_audit_event (path, time DESC);
```

- **Keys:** `seq` preserves insertion and chain order. `UNIQUE (id, phase)` enforces at most one `before` and one `after` row per call. `UNIQUE (source_host, source_file, byte_offset)` guarantees idempotent backfill.
- **Indexes:** support time-range audits (`time DESC`) and refusal analysis (`decision, code, time DESC`), plus endpoint history (`path, time DESC`).

#### 4. `factory.content_audit_event` (from `content-audit.jsonl`)

```sql
CREATE TABLE factory.content_audit_event (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_host text NOT NULL,
  source_file text NOT NULL,
  byte_offset bigint NOT NULL,
  time timestamptz NOT NULL,
  verb text NOT NULL,
  caller text NOT NULL,
  repo text NOT NULL,
  number integer NOT NULL,
  scan text NOT NULL CHECK (scan IN ('pass', 'not-needed')),
  loaded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source_host, source_file, byte_offset)
);

CREATE INDEX content_audit_event_repo_number_time_idx
  ON factory.content_audit_event (repo, number, time DESC);

CREATE INDEX content_audit_event_time_idx
  ON factory.content_audit_event (time DESC);
```

#### 5. `factory.repo_bootstrap_event` (from `repo-bootstrap.jsonl`)

```sql
CREATE TABLE factory.repo_bootstrap_event (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_host text NOT NULL,
  source_file text NOT NULL,
  byte_offset bigint NOT NULL,
  v integer NOT NULL,
  ts timestamptz NOT NULL,
  repo text NOT NULL,
  created boolean NOT NULL,
  changed jsonb NOT NULL,
  verified boolean NOT NULL,
  loaded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source_host, source_file, byte_offset)
);

CREATE INDEX repo_bootstrap_event_repo_ts_idx
  ON factory.repo_bootstrap_event (repo, ts DESC);

CREATE INDEX repo_bootstrap_event_unverified_ts_idx
  ON factory.repo_bootstrap_event (ts DESC)
  WHERE NOT verified;
```

#### 6. `factory.merge_write_event` and `factory.bypass_merge_event` (from `merge-writes.jsonl` and `bypass-merges.jsonl`)

```sql
CREATE TABLE factory.merge_write_event (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_host text NOT NULL,
  source_file text NOT NULL,
  byte_offset bigint NOT NULL,
  at timestamptz NOT NULL,
  verb text NOT NULL,
  repo text NOT NULL,
  pr integer NOT NULL,
  reason text,
  loaded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source_host, source_file, byte_offset)
);

CREATE INDEX merge_write_event_repo_pr_at_idx
  ON factory.merge_write_event (repo, pr, at DESC);

CREATE INDEX merge_write_event_at_idx
  ON factory.merge_write_event (at DESC);

CREATE TABLE factory.bypass_merge_event (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  source_host text NOT NULL,
  source_file text NOT NULL,
  byte_offset bigint NOT NULL,
  at timestamptz NOT NULL,
  repo text NOT NULL,
  pr integer NOT NULL,
  head text NOT NULL,
  review text NOT NULL,
  review_launch text NOT NULL,
  check_runs jsonb NOT NULL,
  caller_launch text NOT NULL,
  result text NOT NULL,
  loaded_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (source_host, source_file, byte_offset)
);

CREATE INDEX bypass_merge_event_repo_pr_at_idx
  ON factory.bypass_merge_event (repo, pr, at DESC);

CREATE INDEX bypass_merge_event_head_idx
  ON factory.bypass_merge_event (head);
```

### Roles and privileges

`factory_owner` owns the `meta` and `factory` schemas and runs migrations under a PostgreSQL advisory lock inside one transaction per version. Following the `tbhbdev analytics` pattern, grant the loader and reader database access explicitly after revoking public access.

```sql
REVOKE CONNECT, TEMPORARY ON DATABASE factory FROM PUBLIC;
GRANT CONNECT ON DATABASE factory TO factory_loader, factory_reader;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

GRANT USAGE ON SCHEMA meta, factory TO factory_loader, factory_reader;
GRANT SELECT, INSERT, UPDATE ON meta.load, factory.agent_run TO factory_loader;
GRANT SELECT, INSERT ON factory.admin_audit_event, factory.content_audit_event,
  factory.repo_bootstrap_event, factory.merge_write_event, factory.bypass_merge_event
  TO factory_loader;
GRANT SELECT ON ALL TABLES IN SCHEMA meta, factory TO factory_reader;
```

All role passwords use Salted Challenge Response Authentication Mechanism (SCRAM) stored in 1Password.

### Backfilling from log files

1. **Schema setup:** ops creates the empty `factory` database and `factory_owner` role with `CREATEROLE`. A migration runner applies `0001_initial.sql` under an advisory lock and records `version = 1` in `meta.migration`.
2. **Idempotent backfill:** a loader reads each host's `.jsonl` files from the next unread byte, `meta.load.byte_offset` (default `0`).
   - **Malformed-line tolerance:** if a line isn't valid JSON (such as an interrupted rollback fragment in `calls.jsonl`), the loader logs a warning and skips that line instead of halting.
   - **Run upsert:** `index.jsonl` rows use `INSERT ... ON CONFLICT (host, run) DO UPDATE` to replace the run state and its `source_byte_offset`. The update requires an incoming line's starting byte offset strictly greater than the stored offset. File order wins even when `ended` values match, as in `runfiles.latest()`.
   - **Run source:** for this migration, each host has one stable, append-only `index.jsonl`. The loader checks for replacement or truncation before comparing offsets. If either occurs, the loader stops ingesting that source pending reconciliation and preserves its existing offsets.
   - **Event append:** all audit and event tables use `INSERT ... ON CONFLICT DO NOTHING` on `(source_host, source_file, byte_offset)` (and `(id, phase)` for `admin_audit_event`).
   - **Checkpoint:** after committing each batch, the loader records the next unread byte in `meta.load`.
3. **Transition and cutover:**
   - During transition, hosts continue writing local `.jsonl` files while the loader tails them into Postgres.
   - Tools can enable direct Postgres writes per command once the loader catches up, using `source_file = 'direct'` and a synthetic monotonic or UUID `byte_offset` (or nullable source columns in a follow-up migration). `tbhbdev admin` keeps its local hash-chained `calls.jsonl` as primary so fail-closed auditing never depends on database availability.

#### Run replay example

The `ended` values match. At byte `0` the line has `kept = false`, while at byte `400` it has `kept = true`. This example changes `kept` and the stored offset. In a full upsert, the loader uses the same offset check to replace the run state.

```sql
PREPARE load_run_line (bigint, boolean) AS
INSERT INTO factory.agent_run AS stored (
  host, run, source_byte_offset, index_v, request_v, kind, harness, model,
  account, repo, state, started, ended, kept
) VALUES (
  'host-a', 'run-a', $1, 1, 1, 'task', 'codex', 'example-model',
  'example-account', 'example/repo', 'ended', '2026-12-06 02:00:00+00',
  '2026-12-06 02:01:00+00', $2
)
ON CONFLICT (host, run) DO UPDATE
SET kept = EXCLUDED.kept, source_byte_offset = EXCLUDED.source_byte_offset
WHERE EXCLUDED.source_byte_offset > stored.source_byte_offset;

BEGIN;
EXECUTE load_run_line(0, false);
EXECUTE load_run_line(400, true);
COMMIT;
```

If the loader stops after this commit and before updating `meta.load`, it starts again at byte `0` and replays both lines. Replay preserves `kept = true` and `source_byte_offset = 400`.

## Risks and unknowns

| Risk or unknown | Effect if it goes wrong | What handles it | Evidence |
| --- | --- | --- | --- |
| `index.jsonl` field evolution (`class` vs `run_class`, legacy exit code) | Backfill fails on older rows | `runfiles.canonical_record` normalizes legacy keys before insert, and `jsonb` absorbs extra telemetry | Existing in `runfiles.py` |
| Interrupted partial JSON lines in `calls.jsonl` | Backfill halts on parse error | Skip invalid JSON lines with a warning, matching the `admin.md` reader contract | Existing in `admin.md` |
| Log rotation resets `byte_offset` to `0` | Loader skips a rotated file or compares offsets from different files | Key audit checkpoints on the rotated filename (`segment-N.jsonl`). Stop ingesting a replaced or truncated `index.jsonl` pending reconciliation | `audit_receiver.py` uses numbered segments. The run loader needs replacement and truncation detection |
| Direct database writes collide with `NOT NULL` `(source_host, source_file, byte_offset)` | Direct writers need synthetic values | Follow-up migration can relax `source_*` to nullable when direct writes replace the loader | New |

## Plan

| Step | What changes | Done when | Owner |
| --- | --- | --- | --- |
| 1 | Review and approve this schema design | `status` moves to `decided` | tools |
| 2 | Create `factory` database and `factory_owner`, `factory_loader`, and `factory_reader` credentials on shared Postgres | `factory_owner` connects via SCRAM | ops |
| 3 | Add `0001_initial.sql` and migration/contract tests (modeled on `tbhbdev analytics`) | Targeted unit and disposable Postgres tests pass | tools |
| 4 | Add the JSON Lines backfill loader with `meta.load` checkpoints | Backfill of sample `index.jsonl`, `calls.jsonl`, `content-audit.jsonl`, `repo-bootstrap.jsonl`, `merge-writes.jsonl`, and `bypass-merges.jsonl` is idempotent | tools |
| 5 | Enable scheduled backfill on agent hosts and verify row counts against source files | `meta.load` advances cleanly across hosts | ops / tools |

### Later

- Direct PostgreSQL writes from non-critical command-line ledgers (`content-audit`, `repo-bootstrap`, `merge-writes`) with local fallback.
- Partitioning or retention policies on `factory.admin_audit_event` and `factory.agent_run` once row counts grow.
- Grafana dashboards reading from `factory_reader`.
