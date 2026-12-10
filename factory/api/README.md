# API

The factory API is defined by one OpenAPI 3.0.3 contract, `openapi/api.yaml`. It defines `/v1/version`, `/healthz`, and `/readyz`.

`internal/gen/api.gen.go` is the strict server that `oapi-codegen` generates from the contract. Do not edit it. `//factory/api/internal/gen:gen_diff_test` fails when it differs from a fresh run.

After you edit the contract, regenerate the server from `factory/api`:

```sh
go tool oapi-codegen -config openapi/server.cfg.yaml -o internal/gen/api.gen.go openapi/api.yaml
```

`//factory/api/openapi:openapi_test` checks that the contract is valid and defines the three paths.
