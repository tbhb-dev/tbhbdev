---
description: No tagged pgvectorscale release supports Postgres 19 as of 2026-12-11; the only support is an open pull request.
status: draft
tags: [postgres, pgvectorscale, research]
title: pgvectorscale support for Postgres 19
type: Reference
---

# pgvectorscale support for Postgres 19

<!-- cspell:words pgvectorscale pgrx -->

## Answer

No tagged `pgvectorscale` release lists Postgres 19 as supported, as of 2026-12-11. The question stays open. The shared Postgres image cannot pin a release tag for `pgvectorscale` yet.

## Evidence

| Source | Finding |
| --- | --- |
| Latest release, `0.9.1` (2026-09-04) | Commit `9d9851ce9966f01cdbbdc80e510d4938e3cd26bf`. Its `Cargo.toml` has features `pg14` to `pg18`, defaults to `pg18`, and pins `pgrx` to `=0.16.1`. No `pg19` feature. |
| `main` branch | Version `0.9.2-dev`. Same features and `pgrx` pin as `0.9.1`. No `pg19` feature. |
| README | Builds against `pg18` only. |
| Pull request 287, "feat: add pg19 support" | Open and not a draft, last updated 2026-12-09. Head commit `4791a678df8104e53c622c8833aefc8f0042948a`. Adds a `pg19` feature and pins `pgrx` and `pgrx-tests` to `=0.19.5`. |

## What this means

- Release tags from `0.0.1` to `0.9.1` all predate Postgres 19 support. No tag reports a first supporting commit.
- The `cargo-pgrx` version for Postgres 19 is the one that matches `pgrx`. Pull request 287 pins `pgrx` to `=0.19.5`, so `cargo-pgrx` `0.19.5` goes with it. Its pin can change before a merge.
- Pinning the pull request head is the only way to build `pgvectorscale` for 19 today. Build the extension with `cargo pgrx init --pg19` against that head.

## Next check

Look again when a release newer than `0.9.1` appears or pull request 287 merges. Read its `Cargo.toml` for a `pg19` feature. Record the tag, its commit, and the `pgrx` pin then.
