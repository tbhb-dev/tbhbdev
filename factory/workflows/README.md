# Workflows

The workflows service is the home of the Temporal workflows of the factory.
Build it with `bazelisk build //factory/workflows/cmd/tbhbdev-workflows`.
Run its tests with `bazelisk test --config=ci //factory/workflows/...`.

The binary `tbhbdev-workflows` has the `version` command, which prints the build version.

A new workflows release builds `//factory/workflows/container:image_multiarch` in the `release-components` workflow and pushes it by digest. `release-image.json` carries that digest and the hash of `ops/apps/workflows/compose.yaml`. Add `factory/workflows` to `RELEASE_COMPONENTS` to enable the releases, and `factory/db` for the db image.
