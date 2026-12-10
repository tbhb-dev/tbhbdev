# API

`openapi/api.yaml` defines the factory API in OpenAPI 3.0.3. It specifies the version endpoint at `/v1/version`, the liveness endpoint at `/healthz`, and the readiness endpoint at `/readyz`.

Run `bazelisk test //factory/api/openapi:openapi_test` to check the contract version, operations, and response codes.
