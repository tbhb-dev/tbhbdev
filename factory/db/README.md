# Factory database

The schema package applies the migrations embedded in this module, forward only, to Postgres, and reports whether the database is at the embedded latest version.
Migration 0001 creates the `schema_info` table. Migration 0002 creates `users`, unique on (`provider`, `provider_user_id`), and `user_sessions`, whose `user_id` key cascades, for the API's GitHub sign-in sessions.
Migration 0003 creates `entity_owners`, which assigns at most one existing user to each issue or pull request identified by kind, repository, and number.
Migration 0004 creates `write_receipts` to associate a scoped UUID v4 key with a request hash for at least 24 hours.
Migration 0005 adds the response status, safe body, and headers to `write_receipts`, so a retry can replay the saved response.
A migration that fails midway leaves the schema dirty, and the check fails until someone repairs it.

Run `tbhbdev-db migrate up` to apply the migrations and grant table and default privileges on `public` to `factory_app` and `factory_ro`. Run `tbhbdev-db check` to read the schema version. On success, `check` prints a line such as `current (schema version 5)`. With `check --json`, the numeric `database_schema_version` field reports the database version and `schema_version` identifies the JSON format. The `version` command prints the build version.
Both `migrate up` and `check` read `DATABASE_URL`. They require a direct connection to Postgres as `factory_owner`. A URL with PgBouncer's port 6432 or a `.ts.net` host fails because the private Postgres service forwards to PgBouncer. `check` also reads `APP_DATABASE_URL_FILE`, which holds a Postgres URL for `factory_app` (including via PgBouncer), and verifies that `factory_app` can read the current non-dirty version from `schema_migrations`.
The `release-components` workflow publishes `ghcr.io/tbhb-dev/tbhbdev-db` by digest with a provenance attestation. The release includes `release-image.json` with the hash of `ops/apps/db/compose.yaml`. Compose requires an image digest and runs `migrate up` followed by `check`.

The schema tests start Postgres without Docker. They download the binaries from the pinned Postgres image.
Beyond the version check, the schema test reads `pg_catalog` for rules `database-007`, `database-022` and `database-025` of the database standard, and `//factory/db:squawk_test` lints the migrations with a pinned Squawk configured in `.squawk.toml`.
Run them with `bazelisk test //factory/db/...`.

Licensed under the [Apache License 2.0](../../LICENSE).
