# Factory API clients

The Go client exposes the version, schema, liveness, and readiness endpoints in the [Factory API contract](../api/openapi/api.yaml).

After editing the contract, regenerate the client from the repository root. Bazel builds the pinned generator.

```sh
bazelisk build //factory/api-clients/go:generate
cp .bazel-bin/factory/api-clients/go/rendered_client.go.txt factory/api-clients/go/client.gen.go
```

The compatibility test compares the current contract with its version at the Git merge base with `origin/main`. Run it from a checkout with that ref and its history available.

```sh
bazelisk test //factory/api-clients/go:client_diff_test \
  //factory/api-clients:breaking_test
```
