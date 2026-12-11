---
description: No tagged `pgvectorscale` release supports Postgres 19 as of 2026-12-11. An open pull request holds the support.
status: draft
tags: [postgres, pgvectorscale, research]
title: "`pgvectorscale` support for Postgres 19"
type: Reference
---

# `pgvectorscale` support for Postgres 19

<!-- cspell:words pgvectorscale pgrx -->

## Answer

No tagged `pgvectorscale` release lists Postgres 19 as supported, as of 2026-12-11. No first-supporting tag exists, so it has no commit or `cargo-pgrx` version to report. The shared Postgres image can't pin a `pgvectorscale` release tag for 19.

## Evidence

| Source | Finding |
| --- | --- |
| Latest release, `0.9.1` (2026-09-04) | Commit `9d9851ce9966f01cdbbdc80e510d4938e3cd26bf`. Its `Cargo.toml` has features `pg14` to `pg18`, defaults to `pg18`, and pins `pgrx` to `=0.16.1`. No `pg19` feature. |
| `main` branch | Version `0.9.2-dev`. Same features and `pgrx` pin as `0.9.1`. No `pg19` feature. |
| README | Builds against `pg18`. |
| Pull request 287, "feat: add pg19 support" | Open and not a draft, last updated 2026-12-09. Head commit `4791a678df8104e53c622c8833aefc8f0042948a`. Adds a `pg19` feature and pins `pgrx` and `pgrx-tests` to `=0.19.5`. |

## What this means

- Every release tag from `0.0.1` to `0.9.1` predates Postgres 19 support.
- `cargo-pgrx` must match the `pgrx` pin. Pull request 287 pins `pgrx` to `=0.19.5`, so `cargo-pgrx` `0.19.5` goes with it. The pin can change before a merge.
- Building from the pull request head is the way to get `pgvectorscale` on Postgres 19 today.

## Next check

Look again when a release newer than `0.9.1` appears or pull request 287 merges. Read its `Cargo.toml` for a `pg19` feature. Record the tag with its commit, and the `pgrx` pin.
