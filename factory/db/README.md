# Factory database

The schema package applies the migrations embedded in this module, forward only, to Postgres, and reports whether the database is at the embedded latest version.
Migration 0001 creates the `schema_info` table. Migration 0002 creates `users`, unique on (`provider`, `provider_user_id`), and `user_sessions`, whose `user_id` key cascades, for the API's GitHub sign-in sessions.
A migration that fails midway leaves the schema dirty, and the check fails until someone repairs it.

`tbhbdev-db` has three leaves: `migrate up`, `check` and `version`.
`migrate up` and `check` both read `DATABASE_URL`, and they fail on an unset URL or on a user other than `factory_owner`. A URL with PgBouncer's port 6432 or a `.ts.net` host also fails, because the private Postgres service forwards to PgBouncer.
The `release-components` workflow publishes the image `ghcr.io/tbhb-dev/tbhbdev-db` by digest and attaches `release-image.json` with the hash of `ops/apps/db/compose.yaml`. Compose runs `migrate up`, then `check`, and refuses an image reference without a digest.

The tests start an embedded Postgres, so they run without Docker. They download the Postgres binaries from Maven Central on each run.
Beyond the version check, the schema test reads `pg_catalog` for rules `database-007`, `database-022` and `database-025` of the database standard, and `//factory/db:squawk_test` lints the migrations with a pinned Squawk configured in `.squawk.toml`.
Run them with `bazelisk test //factory/db/...`.

Licensed under the [Apache License 2.0](../../LICENSE).
