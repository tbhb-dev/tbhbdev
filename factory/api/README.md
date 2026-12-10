# API

`openapi/api.yaml` defines the factory API in OpenAPI 3.0.3. It specifies the version endpoint at `/v1/version`, the liveness endpoint at `/healthz`, and the readiness endpoint at `/readyz`.

Start the API on port 8080 with `bazelisk run //factory/api/cmd/tbhbdev-api -- serve`. The server needs no database. Use `version` in place of `serve` to print the same build version as `/v1/version`.

Run `bazelisk test //factory/api/...` to check the contract, the generated server, and the routes. Run the generator from the API module after editing the contract.

```sh
GOWORK=off go tool oapi-codegen -config openapi/server.cfg.yaml -o internal/gen/api.gen.go openapi/api.yaml
```
