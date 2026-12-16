# Model context protocol server

<!-- cspell:words toolset toolsets -->

The module builds `tbhbdev-mcp`, a stdio server for the Model Context Protocol (MCP) that sends channel notifications to Claude Code.
Its `internal/channel` package holds the channel core. Run the tests with `bazelisk test --config=ci //factory/mcp/...`.

`channel.Serve` runs one session over a transport and declares `claude/channel` under the experimental capabilities.
`channel.Select` returns the toolsets that a list of names lists and refuses an unknown name with the known toolsets.
A toolset sends a channel notification with `Notify(meta, content)`. `Notify` clips each meta value to 256 bytes and the content to 64 KiB.

`internal/escalations` reads the session escalation inbox through a `Source`.
`FileSource` reads a JSON lines file and follows rotation. It logs invalid rows and skips them.
`Inbox.Poll` sends a page at once and again each hour until someone answers it. Rows of other classes never notify.
A rolling hour holds at most 4 sends in the send log: a new page needs fewer than 4, and a repeat needs fewer than 3. `Poll` returns the items it holds for a free slot, for the heartbeat.
The cursor stops before the first item that may still send. A restart resumes at cursor plus 1.
Processes with one key share the cursor under a lock on the state file (mode 0600).
Each notification appends a send row (time, key hash, class, every id) to the shared send log.

`internal/debounce` is the batching core of the events toolset. `Batcher.Add` groups events by repository, item, and kind.
A batch goes out after 10 seconds of quiet, or 60 seconds after its first event. The `Batcher` holds at most 1000 open keys. A new key past that sends the oldest batch.
A window of 0 and a closed pull request go out at once and send the key's open batch first. A batch lists up to 50 earlier events and counts the rest.
`Cursor` never passes the first event of an open batch. Callers pass the time in, so tests use a fake clock.
The NATS consumer, the tools, the `awrel` import and `check_delivery` follow in a later change.

`internal/github` holds the GitHub subscription store, filter validation, durable consumer naming, and generic payload compaction for the `github` toolset.
`Store.Subscribe` and `Store.Unsubscribe` manage per-session filters on event, action, repository, conclusion, name, and workflow path.
`Compact` drops URL and metadata fields while reducing user and repository objects. It trims strings past 2 KiB on a character boundary.
`NewToolset` binds a durable JetStream pull consumer per session key, `ChannelToolset` registers the `subscribe` and `unsubscribe` tools, and `Run` compacts matching envelopes into channel notifications. Per-event keep-lists follow in a later change.

`cmd/tbhbdev-mcp` serves the `github` toolset over stdio through `internal/cli`.
It reads `--nats-url`, `--nats-creds` and `--session-key`, or `TBHBDEV_MCP_NATS_URL`, `TBHBDEV_MCP_NATS_CREDS` and `TBHBDEV_MCP_SESSION_KEY`. `--toolset` picks toolsets by name. The default is all.
Wiring the `escalations` and events batching toolsets in follows later.

Licensed under the [Apache License 2.0](../../LICENSE).
