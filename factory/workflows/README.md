# Workflows

The workflows service is the home of the Temporal workflows of the factory.
Build it with `bazelisk build //factory/workflows/cmd/tbhbdev-workflows`.
Run its tests with `bazelisk test --config=ci //factory/workflows/...`.

The binary `tbhbdev-workflows` has the `version` command, which prints the build version.

The `release-components` workflow builds `//factory/workflows/container:image_multiarch` for each new workflows release and pushes the image by digest. It attaches `release-image.json` with the digest and the hash of `ops/apps/workflows/compose.yaml`. Enable workflows releases by including `factory/workflows` in `RELEASE_COMPONENTS`, and likewise `factory/db` for the db image.
