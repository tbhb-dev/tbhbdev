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
`Inbox.Poll` sends a page at once and again each hour until someone answers it.
The first unsent digest item opens a fixed 20-minute window, and the window then sends its unanswered items.
A digest item past its due joins the next digest once. Each notification marks items past their due as `overdue`. Rows of other classes never notify.
A rolling hour holds at most 4 sends in the send log: a new page needs fewer than 4, and other notifications need fewer than 3. `Poll` returns the items it holds for a free slot, for the heartbeat. A notification shows at most 10 item lines.
The cursor stops before the first item that may still send. A restart resumes at cursor plus 1.
Processes with one key share the cursor under a lock on the state file (mode 0600).
Each notification appends a send row (time, key hash, class, every id, overdue ids) to the shared send log.

Licensed under the [Apache License 2.0](../../LICENSE).
