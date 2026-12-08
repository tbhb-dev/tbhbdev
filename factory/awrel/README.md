# awrel

`awrel` relays webhooks from providers such as GitHub to coding agents.
Its `mcp` command starts a Model Context Protocol server that streams compacted webhook events into an agent session.
The source came from the standalone repository at the commit that [IMPORT-MAP.toml](IMPORT-MAP.toml) pins.

Build the command with `bazelisk build //factory/awrel/cmd/awrel`.
Run its tests with `bazelisk test --config=ci //factory/awrel/...`.

## Run a tagged version

A release workflow tags each merge to main that changes the module as `factory/awrel/vX.Y.Z`. That workflow creates these tags.
Run a tagged client with `go run go.tbhb.dev/tbhbdev/factory/awrel/cmd/awrel@<tag> mcp`.
