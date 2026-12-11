# Model context protocol server

<!-- cspell:words toolset toolsets -->

The module builds `tbhbdev-mcp`, a stdio server for the Model Context Protocol (MCP) that sends channel notifications to Claude Code.
Its `internal/channel` package holds the channel core, and `cmd/tbhbdev-mcp` builds the binary around it.
`tbhbdev-mcp --toolset escalations` serves the listed toolsets and nothing else; with no `--toolset` it serves them all.
An unknown name exits with status 2 and prints the known names. `--session-key` names the session whose cursor the escalations toolset keeps.
The escalations toolset polls the inbox in `~/.local/state/tbhb/coord` every 5 seconds and sends each notification to the session.
`bazel build --stamp --workspace_status_command=factory/release_status.sh //factory/mcp:tbhbdev-mcp_darwin_arm64` builds the release binary for Apple silicon.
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

Licensed under the [Apache License 2.0](../../LICENSE).
