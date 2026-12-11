# Factory database

The schema package applies the migrations embedded in this module, forward only, to Postgres, and reports whether the database is at the embedded latest version.
Migration 0001 creates the `schema_info` table.
A migration that fails midway leaves the schema dirty, and the check fails until someone repairs it.

`tbhbdev-db` has three leaves: `migrate up`, `check` and `version`.
`migrate up` and `check` both read `DATABASE_URL`. They refuse an unset URL or any user but `factory_owner`, and they refuse PgBouncer's port 6432.
Each release publishes the image `ghcr.io/tbhb-dev/tbhbdev-db` by digest.

The tests start an embedded Postgres, so they run without Docker. They download the Postgres binaries from Maven Central on each run.
Run them with `bazelisk test //factory/db/...`.

Licensed under the [Apache License 2.0](../../LICENSE).
