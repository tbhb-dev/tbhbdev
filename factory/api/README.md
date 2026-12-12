# API

`openapi/api.yaml` defines the factory API in OpenAPI 3.0.3. It specifies the version endpoint at `/v1/version`, the schema endpoint at `/v1/schema`, the liveness endpoint at `/healthz`, and the readiness endpoint at `/readyz`.

Start the API on port 8080 with `bazelisk run //factory/api/cmd/tbhbdev-api -- serve`. The server needs a database (below). Use `version` in place of `serve` to print the same build version as `/v1/version`.

Run `healthcheck` to probe `/healthz` and exit with the probe status. Both `serve` and `healthcheck` read `api.listen` from the shared configuration. Set `TBHBDEV_API_LISTEN` to override the file setting or pass `--listen` to override both.

## Database

`serve` reads `DATABASE_URL` from the file named by `TBHBDEV_API_DATABASE_URL_FILE` and refuses to start when the variable is unset or the file is missing or invalid. The URL uses the `factory_app` role and PgBouncer's port. The pool connects on first use, and the API starts while the database is down. It doesn't send named prepared statements, which PgBouncer's transaction mode doesn't keep. `/readyz` answers 503 while the database doesn't answer a ping. `GET /v1/schema` returns the migration version from `schema_migrations`, the table the `db` module's migrations keep, and answers 503 when the database fails or the schema is dirty.

## Caller authentication

Requests under `/v1` require an `Authorization: Bearer` token. The version, liveness, and readiness probes accept unauthenticated requests, and `/v1/schema` needs a caller token. Each deployment sets `TBHBDEV_API_ENVIRONMENT` and a `TBHBDEV_API_CALLERS` JSON object that maps principal names to `SHA-256` token digests in hex. When the registry is empty, all guarded requests return 401.

Issue each caller a separate token in the form `environment.principal.secret`. Generate the secret from 32 random bytes encoded as hex, then hash the entire token without a trailing newline to register it. Use distinct secrets for each environment and caller. To revoke a token, remove its digest and restart the API.

Send caller tokens over HTTPS.

## GitHub sessions

Register the digest of the web backend's service token under `bff` in `TBHBDEV_API_CALLERS`. The session routes require that principal.

Set `TBHBDEV_API_GITHUB_CLIENT_ID` and `TBHBDEV_API_GITHUB_ORG` for the GitHub App and the organization whose active members can sign in. Store the GitHub App secret and the token keys in files. Point `TBHBDEV_API_GITHUB_CLIENT_SECRET_FILE` and `TBHBDEV_API_TOKEN_KEYS_FILE` at those files. Write each token key as `id:hex` with a 32-byte key encoded in hex. Put the active key first. Keep old keys until their sessions end.

- `POST /v1/sessions` takes `provider` (`github`), `code`, `verifier`, and `redirect_uri`. The API exchanges the code and checks the user's organization membership. For an active member it creates a session and returns 201 with `session_id`, `user`, and `expires_at`. GitHub code and credential rejections return 400 with `error` set to `bad_code` or `client_credentials`. Unconfirmed membership returns 403.
- `GET /v1/sessions/{id}` returns the user's `id` and `login` for a live session. The API returns 401 if the web backend requested revocation or if the session reached its seven-day limit. A 24-hour gap between requests also ends the session.
- `DELETE /v1/sessions/{id}` ends the session and attempts to revoke the GitHub access token. A GitHub revoke failure leaves the local session revoked.

## Checks

Run `bazelisk test //factory/api/...` to test the HTTP routes and check that the Go server matches the contract. After a contract edit, regenerate the server from the repository root.

```sh
bazelisk build //factory/api/openapi:generated_server
cp .bazel-bin/factory/api/openapi/rendered_api.go.txt factory/api/internal/gen/api.gen.go
```
