# Workflows

Build the factory's Temporal worker with `bazelisk build //factory/workflows/cmd/tbhbdev-workflows`.
Run its tests with `bazelisk test --config=ci //factory/workflows/...`.

The binary `tbhbdev-workflows` has the `version` command, which prints the build version, and the `serve` command, which answers `GET /version` on `--listen` (or `TBHBDEV_WORKFLOWS_LISTEN`, default `:8080`) until a signal drains it. When `--deployment-name` enables the worker, `/healthz` reports worker readiness and `--build-id` defaults to the binary's build version.

The worker polls the dispatcher's `factory` task queue. `Issue`, `PR`, and `Plan` each return the routing input from one opening signal (`issue_opened`, `pr_opened`, and `plan_opened`, respectively).

A new workflows release builds `//factory/workflows/container:image_multiarch` in the `release-components` workflow and pushes it by digest. `release-image.json` records that digest and the hash of `ops/apps/workflows/compose.yaml`. Add `factory/workflows` to `RELEASE_COMPONENTS` to enable the releases, and `factory/db` for the db image. Compose publishes the listener on `127.0.0.1:8080`, so the deploy agent's `checks.workflows` entry is `http://127.0.0.1:8080/version`.

Compose connects to the Temporal frontend in the `factory` namespace over mutual Transport Layer Security (TLS). The deploy agent role supplies the endpoint and certificate files. Set the running build as the current version of the `workflows` worker deployment in Temporal before sending factory workflow starts to it. [Deploy agent role](../../ops/ansible/roles/deploy_agent/README.md)
