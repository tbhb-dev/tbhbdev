# API

`openapi/api.yaml` defines the factory API in OpenAPI 3.0.3. It specifies the version endpoint at `/v1/version`, the liveness endpoint at `/healthz`, and the readiness endpoint at `/readyz`.

Start the API on port 8080 with `bazelisk run //factory/api/cmd/tbhbdev-api -- serve`. The server starts without a database. Use `version` in place of `serve` to print the same build version as `/v1/version`.

Run `healthcheck` to probe `/healthz` and exit with the probe status. Both `serve` and `healthcheck` read `api.listen` from the shared configuration. Set `TBHBDEV_API_LISTEN` to override the file setting or pass `--listen` to override both.

Run `bazelisk test //factory/api/...` to test the HTTP routes and check that the Go server matches the contract. After a contract edit, regenerate the server from the repository root.

```sh
bazelisk build //factory/api/openapi:generated_server
cp .bazel-bin/factory/api/openapi/rendered_api.go.txt factory/api/internal/gen/api.gen.go
```
