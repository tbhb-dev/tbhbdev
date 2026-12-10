# API

`tbhbdev-api serve` listens on port 8080.

```sh
bazelisk run //factory/api/cmd/tbhbdev-api -- serve
```

The routes come from `openapi/api.yaml`.

- `/v1/version` returns the same build version as the `version` subcommand.
- `/healthz` and `/readyz` return HTTP 200 as soon as the server accepts requests.

## Regenerate the server

After editing the OpenAPI contract, run these commands from the repository root.

```sh
bazelisk build //factory/api/internal/gen:fresh
cp .bazel-bin/factory/api/internal/gen/fresh.go.txt factory/api/internal/gen/api.gen.go
```
