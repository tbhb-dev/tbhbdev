# Factory API clients

The Go and Python clients expose the version, schema, liveness, and readiness endpoints in the [Factory API contract](../api/openapi/api.yaml).

After editing the contract, regenerate the client from the repository root. Bazel builds the pinned generator.

```sh
bazelisk build //factory/api-clients/go:generate
cp .bazel-bin/factory/api-clients/go/rendered_client.go.txt factory/api-clients/go/client.gen.go
```

For the Python client, run `uv tool run openapi-python-client==0.30.0 generate --path "$REPO_ROOT/factory/api/openapi/api.yaml"` in a scratch directory, where `REPO_ROOT` is the absolute path of the repository root. Copy the generated modules over `factory/api-clients/python/factory_api_client`, but keep the empty package initializers. `generate_test` repeats that run and fails on drift.

```sh
bazelisk test //factory/api-clients/python:client_test
bazelisk test //factory/api-clients/python:generate_test --test_env=PATH --test_env=HOME
```

The compatibility test compares the current contract with its version at the Git merge base with `origin/main`. Run it from a checkout with that ref and its history available.

```sh
bazelisk test //factory/api-clients/go:client_diff_test \
  //factory/api-clients:breaking_test
```
