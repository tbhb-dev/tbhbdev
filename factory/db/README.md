# Factory database

The schema package applies the migrations embedded in this module, forward only, to Postgres, and reports whether the database is at the embedded latest version.
Migration 0001 creates the `schema_info` table.
A migration that fails midway leaves the schema dirty, and the check fails until someone repairs it.

The tests start an embedded Postgres, so they run without Docker. They download the Postgres binaries from Maven Central on each run.
Beyond the version check, the schema test reads `pg_catalog` for rules `database-007`, `database-022` and `database-025` of the database standard, and `//factory/db:squawk_test` lints the migrations with a pinned Squawk configured in `.squawk.toml`.
Run them with `bazelisk test //factory/db/...`.

Licensed under the [Apache License 2.0](../../LICENSE).
