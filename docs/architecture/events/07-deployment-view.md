# 7. Deployment view

For Linux AMD64 and ARM64, the release workflow packages a static Go binary in a distroless image. Compose takes the digest-pinned image reference at deploy time. Inside the container, the process runs as user `65532` on a read-only filesystem. Compose drops all capabilities and mounts no data volume.

`serve` defaults to `:8080`. The `--listen` flag overrides `TBHBDEV_EVENTS_LISTEN`. The container health check runs the same binary with the `healthcheck` command.

[Image definition](../../../factory/events/container/BUILD.bazel) · [Compose manifest](../../../ops/apps/events/compose.yaml)
