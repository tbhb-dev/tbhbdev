// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package channel serves one MCP session over a transport and sends channel
// notifications to Claude Code on behalf of its toolsets.
package channel

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"sync"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const (
	// Capability is the experimental capability that turns on channel delivery.
	Capability = "claude/channel"
	// Method is the notification method that carries a channel message.
	Method = "notifications/claude/channel"
	// MaxMeta is the byte limit of one meta value.
	MaxMeta = 256
	// MaxContent is the byte limit of the content.
	MaxContent = 64 * 1024
	serverName = "tbhbdev-mcp"
)

var (
	errNoConnection   = errors.New("no MCP connection")
	errUnknownToolset = errors.New("unknown toolset")
)

// Toolset registers its tools on the server and keeps the notifier to send channel messages.
type Toolset struct {
	Register func(server *mcp.Server, notifier *Notifier)
	Name     string
}

// Select returns the known toolsets that names lists, or every known toolset when names is empty.
func Select(known []Toolset, names []string) ([]Toolset, error) {
	if len(names) == 0 {
		return known, nil
	}

	selected := make([]Toolset, 0, len(names))

	for _, name := range names {
		found := false

		for _, toolset := range known {
			if toolset.Name == name {
				selected = append(selected, toolset)
				found = true

				break
			}
		}

		if !found {
			list := make([]string, 0, len(known))
			for _, toolset := range known {
				list = append(list, toolset.Name)
			}

			return nil, fmt.Errorf("%w %q; known toolsets: %s", errUnknownToolset, name, strings.Join(list, ", "))
		}
	}

	return selected, nil
}

// Serve runs one session over transport with the toolsets until the client disconnects.
func Serve(
	ctx context.Context, logger *slog.Logger, transport mcp.Transport, version string, toolsets []Toolset,
) error {
	notifier := &Notifier{inner: transport, conn: nil, mu: sync.Mutex{}}

	// Keep SDK defaults for the options this server does not set.
	options := new(mcp.ServerOptions)
	options.Logger = logger
	options.Capabilities = &mcp.ServerCapabilities{
		Experimental: map[string]any{Capability: map[string]any{}},
		Tools:        &mcp.ToolCapabilities{},
	}
	// These versions use initialize, which supplies the client's name.
	options.SupportedProtocolVersions = []string{"2025-11-25", "2025-06-18", "2025-03-26"}

	server := mcp.NewServer(&mcp.Implementation{Name: serverName, Version: version}, options)

	for _, toolset := range toolsets {
		toolset.Register(server, notifier)
	}

	err := server.Run(ctx, notifier)
	if err != nil {
		return fmt.Errorf("serve MCP: %w", err)
	}

	return nil
}

// Notifier retains the SDK connection so toolsets can write channel
// notifications. The SDK has no public API for sending them, but the
// connection can write a JSON-RPC request with no ID.
type Notifier struct {
	inner mcp.Transport
	conn  mcp.Connection
	mu    sync.Mutex
}

// Connect implements mcp.Transport and keeps the connection.
func (n *Notifier) Connect(ctx context.Context) (mcp.Connection, error) {
	conn, err := n.inner.Connect(ctx)
	if err != nil {
		return nil, fmt.Errorf("connect MCP transport: %w", err)
	}

	n.mu.Lock()
	n.conn = conn
	n.mu.Unlock()

	return conn, nil
}

// Notify sends one channel notification. It clips each meta value to MaxMeta bytes and the content to MaxContent bytes.
func (n *Notifier) Notify(ctx context.Context, meta map[string]string, content string) error {
	clipped := make(map[string]string, len(meta))
	for key, value := range meta {
		clipped[key] = clip(value, MaxMeta)
	}

	params, err := json.Marshal(struct {
		Meta    map[string]string `json:"meta"`
		Content string            `json:"content"`
	}{Meta: clipped, Content: clip(content, MaxContent)})
	if err != nil {
		return fmt.Errorf("encode channel notification: %w", err)
	}

	n.mu.Lock()
	conn := n.conn
	n.mu.Unlock()

	if conn == nil {
		return errNoConnection
	}

	err = conn.Write(ctx, &jsonrpc.Request{ID: jsonrpc.ID{}, Method: Method, Params: params, Extra: nil})
	if err != nil {
		return fmt.Errorf("write channel notification: %w", err)
	}

	return nil
}

// clip cuts value to at most limit bytes without splitting a character.
func clip(value string, limit int) string {
	return strings.ToValidUTF8(value[:min(len(value), limit)], "")
}
