# Factory database

The schema package applies the migrations embedded in this module, forward only, to the Postgres database at a URL.
It reports the schema version, the dirty flag, and whether the database is at the embedded latest version.
Migration 0001 creates the `schema_info` table.
A migration that fails midway leaves the schema dirty, and the check fails until someone repairs it.

The tests start an embedded Postgres, so they run without Docker. They download the Postgres binaries from Maven Central on each run.
Run them with `bazelisk test //factory/db/...`.

Licensed under the [Apache License 2.0](../../LICENSE).
