# Workflows

The workflows service is the home of the Temporal workflows of the factory.
Build it with `bazelisk build //factory/workflows/cmd/tbhbdev-workflows`.
Run its tests with `bazelisk test --config=ci //factory/workflows/...`.
Consult the [transition tables](docs/transitions/README.md) for the issue, build, and PR workflow designs.

The binary `tbhbdev-workflows` has the `version` command, which prints the build version, and the `serve` command, which answers `GET /healthz` and `GET /version` with 200 on `--listen` (or the environment variable `TBHBDEV_WORKFLOWS_LISTEN`, default `:8080`) until a signal drains it.

A new workflows release builds `//factory/workflows/container:image_multiarch` in the `release-components` workflow and pushes it by digest. `release-image.json` records that digest and the hash of `ops/apps/workflows/compose.yaml`. Add `factory/workflows` to `RELEASE_COMPONENTS` to enable the releases, and `factory/db` for the db image. Compose publishes the listener on `127.0.0.1:8080`, so the deploy agent's `checks.workflows` entry is `http://127.0.0.1:8080/version`.
