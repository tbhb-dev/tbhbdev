# API

`openapi/api.yaml` defines the factory API in OpenAPI 3.0.3. It specifies the version endpoint at `/v1/version`, the schema endpoint at `/v1/schema`, the liveness endpoint at `/healthz`, and the readiness endpoint at `/readyz`.

See the [Factory API architecture](../../docs/architecture/api/index.md) for the service design, diagrams, and decisions.

Start the API on port 8080 with `bazelisk run //factory/api/cmd/tbhbdev-api -- serve`. The server needs a database (below). Use `version` in place of `serve` to print the same build version as `/v1/version`.

Run `healthcheck` to probe `/healthz` and exit with the probe status. Both `serve` and `healthcheck` read `api.listen` from the shared configuration. Set `TBHBDEV_API_LISTEN` to override the file setting or pass `--listen` to override both.

## Database

`serve` reads `DATABASE_URL` from the file named by `TBHBDEV_API_DATABASE_URL_FILE` and refuses to start when the variable is unset or the file is missing or invalid. The URL uses the `factory_app` role and PgBouncer's port. The pool connects on first use, and the API starts while the database is down. It doesn't send named prepared statements, which PgBouncer's transaction mode doesn't keep. `/readyz` answers 503 while the database doesn't answer a ping. `GET /v1/schema` returns the migration version from `schema_migrations`, the table the `db` module's migrations keep, and answers 503 when the database fails or the schema is dirty.

## Caller authentication

Requests under `/v1` require an `Authorization: Bearer` token. The version, liveness, and readiness probes accept unauthenticated requests, and `/v1/schema` needs a caller token. Each deployment sets `TBHBDEV_API_ENVIRONMENT` and a `TBHBDEV_API_CALLERS` JSON object that maps principal names to `SHA-256` token digests in hex. When the registry is empty, all guarded requests return 401.

Issue each caller a separate token in the form `environment.principal.secret`. Generate the secret from 32 random bytes encoded as hex, then hash the entire token without a trailing newline to register it. Use distinct secrets for each environment and caller. To revoke a token, remove its digest and restart the API.

Send caller tokens over HTTPS.

## Sign-in

The session routes require the `bff-web` principal's service token. An active member of the configured GitHub organization gets a seven-day session after GitHub accepts their authorization code. The API stores the encrypted tokens and returns the user and session details.

- `POST /v1/sessions` exchanges a GitHub authorization code and creates a session.
- `GET /v1/sessions/{id}` returns the user's `id` and `login` for a live session. The API returns 401 if the web backend revoked the session or if the session reached its seven-day limit or went idle for 24 hours.
- `DELETE /v1/sessions/{id}` ends the session and attempts to revoke the GitHub access token. A GitHub revoke failure leaves the local session revoked.

Set `TBHBDEV_API_GITHUB_ORG` and provide these files before starting the API.

| Environment variable | File content |
| --- | --- |
| `TBHBDEV_API_GITHUB_CLIENT_ID_FILE` | GitHub App client ID |
| `TBHBDEV_API_GITHUB_CLIENT_SECRET_FILE` | GitHub App client secret |
| `TBHBDEV_API_TOKEN_KEYS_FILE` | Keys as `id:hex` lines, with 32 bytes per key. Put the active key at the top. Keep old keys until their sessions end. |

## Checks

Run `bazelisk test //factory/api/...` to test the HTTP routes and check that the Go server matches the contract. After a contract edit, regenerate the server from the repository root.

```sh
bazelisk build //factory/api/openapi:generated_server
cp .bazel-bin/factory/api/openapi/rendered_api.go.txt factory/api/internal/gen/api.gen.go
```
