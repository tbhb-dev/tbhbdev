# Model context protocol server

<!-- cspell:words toolset toolsets -->

The module builds `tbhbdev-mcp`, a stdio server for the Model Context Protocol (MCP) that sends channel notifications to Claude Code.
Its `internal/channel` package holds the channel core. The binary and its `--toolset` option follow in a later change.
Run the tests with `bazelisk test --config=ci //factory/mcp/...`.

`channel.Serve` runs one session over a transport and declares `claude/channel` under the experimental capabilities.
`channel.Select` returns the toolsets that a list of names lists and refuses an unknown name with the known toolsets.
A toolset sends a channel notification with `Notify(meta, content)`. `Notify` clips each meta value to 256 bytes and the content to 64 KiB.

Licensed under the [Apache License 2.0](../../LICENSE).
