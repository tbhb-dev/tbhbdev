# Frontend backend clients

`typescript` holds `@tbhb-dev/bff-client`, the typed client of the web frontend backend. `openapi-typescript` renders `src/schema.d.ts` from [the web contract](../bff/internal/web/web.yaml), and `openapi-fetch` makes the calls.

After editing the contract, refresh the stored types from the repository root. `schema_diff_test` fails while they differ from the render.

```sh
bazelisk build //factory/bff-clients/typescript:rendered_schema
cp .bazel-bin/factory/bff-clients/typescript/rendered_schema.d.ts factory/bff-clients/typescript/src/schema.d.ts
bazelisk test //factory/bff-clients/typescript:all
```

The Swift package for the native apps is not here yet.
