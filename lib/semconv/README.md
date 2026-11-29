# Semantic conventions registry

`model/` is an OpenTelemetry semantic-conventions registry in the
`definition/2` format. Look here for the `tbhb.*` attributes the agent loop
emits. Names from semantic conventions v1.45.0 and GenAI v0.1.0 come in through
`model/imports.yaml`.

A string attribute is a closed enum or marked `identifier: true`. Never reuse
an imported namespace under `tbhb.`. Run `bazel test //lib/semconv/...` to
parse the files and check the names.
