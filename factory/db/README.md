# Factory database

The schema package applies the migrations embedded in this module, forward only, to Postgres, and reports whether the database is at the embedded latest version.
Migration 0001 creates the `schema_info` table.
A migration that fails midway leaves the schema dirty, and the check fails until someone repairs it.

`tbhbdev-db` has three leaves: `migrate up`, `check` and `version`.
`migrate up` and `check` both read `DATABASE_URL`, and they fail when it is unset or names a user other than `factory_owner`. A URL with PgBouncer's port 6432 or a `.ts.net` host also fails, because the private Postgres service forwards to PgBouncer.
Publishing the image `ghcr.io/tbhb-dev/tbhbdev-db` with each release waits for `ops/apps/db/compose.yaml`.

The tests start an embedded Postgres, so they run without Docker. They download the Postgres binaries from Maven Central on each run.
Run them with `bazelisk test //factory/db/...`.

Licensed under the [Apache License 2.0](../../LICENSE).
