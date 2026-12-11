# Workflows

The workflows service is the home of the Temporal workflows of the factory.
Build it with `bazelisk build //factory/workflows/cmd/tbhbdev-workflows`.
Run its tests with `bazelisk test --config=ci //factory/workflows/...`.

The binary `tbhbdev-workflows` has the `version` command, which prints the build version.
