# Factory API clients

<!-- cspell:words oapi oasdiff -->

The Go module and Python package are generated from the [factory API contract](../api/openapi/api.yaml).
After changing the contract, regenerate both clients from the repository root.

```sh
bazelisk build //factory/api-clients/go:generate
cp .bazel-bin/factory/api-clients/go/client.regenerated.go factory/api-clients/go/client.gen.go

bazelisk run //factory/api-clients/python:generator -- generate \
  --path "$PWD/factory/api/openapi/api.yaml" \
  --config "$PWD/factory/api-clients/python/openapi-python-client.yaml" \
  --custom-template-path "$PWD/factory/api-clients/python/templates" \
  --meta none --fail-on-warning --overwrite \
  --output-path "$PWD/factory/api-clients/python/src/factory_api_client"
```

Each client has a `diff_test` that compares the checked-in source with fresh output.
To check a committed contract's compatibility, run the same oasdiff check as CI.

```sh
bazelisk run //factory/api-clients:breaking -- origin/main HEAD
```
