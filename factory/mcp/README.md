# Model context protocol server

<!-- cspell:words toolset toolsets -->

The module builds `tbhbdev-mcp`, a stdio server for the Model Context Protocol (MCP) that sends channel notifications to Claude Code.
Its `internal/channel` package holds the channel core. The binary and its `--toolset` option follow in a later change.
Run the tests with `bazelisk test --config=ci //factory/mcp/...`.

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

`internal/github` reads GitHub envelopes from the `EVENTS` stream of JetStream through a durable consumer per session key.
`github_subscribe` and `github_unsubscribe` filter on event, action, repository, and conclusion. An empty field matches any value.
The consumer starts at the first subscription with the events that follow it. Each matching event is one channel notification with a compact payload, which `Notify` clips. A failed send leaves the event for redelivery.
The consumer stores the subscriptions in its metadata, and the first `github_subscribe` after a restart restores them before it reads the backlog.

Licensed under the [Apache License 2.0](../../LICENSE).
