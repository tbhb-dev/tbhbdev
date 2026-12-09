// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package channel_test

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/channel"
)

// capture reports the channel notifications that reach the client.
type capture struct {
	transport mcp.Transport
	received  chan<- *jsonrpc.Request
}

//nolint:ireturn // Implement mcp.Transport.
func (c capture) Connect(ctx context.Context) (mcp.Connection, error) {
	conn, err := c.transport.Connect(ctx)

	return captureConn{Connection: conn, received: c.received}, err //nolint:wrapcheck // Pass through the SDK error.
}

type captureConn struct {
	mcp.Connection

	received chan<- *jsonrpc.Request
}

//nolint:ireturn // Implement mcp.Connection.
func (c captureConn) Read(ctx context.Context) (jsonrpc.Message, error) {
	msg, err := c.Connection.Read(ctx)
	if request, ok := msg.(*jsonrpc.Request); ok && request.Method == channel.Method {
		c.received <- request
	}

	return msg, err //nolint:wrapcheck // Pass through the SDK error.
}

// pingToolset has one tool that sends the meta and content it is given.
func pingToolset(name string, meta map[string]string, content string) channel.Toolset {
	return channel.Toolset{
		Name: name,
		Register: func(server *mcp.Server, notifier *channel.Notifier) {
			//nolint:exhaustruct_v5 // Only the tool name and input schema are needed.
			mcp.AddTool(server, &mcp.Tool{Name: name, InputSchema: json.RawMessage(`{"type":"object"}`)},
				func(ctx context.Context, _ *mcp.CallToolRequest, _ json.RawMessage) (*mcp.CallToolResult, any, error) {
					return nil, nil, notifier.Notify(ctx, meta, content)
				})
		},
	}
}

// connect serves the toolsets and returns a client session and the channel notifications it receives.
func connect(t *testing.T, toolsets ...channel.Toolset) (*mcp.ClientSession, <-chan *jsonrpc.Request) {
	t.Helper()

	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	t.Cleanup(cancel)

	serverTransport, clientTransport := mcp.NewInMemoryTransports()
	done := make(chan error, 1)

	go func() { done <- channel.Serve(ctx, slog.New(slog.DiscardHandler), serverTransport, "test", toolsets) }()

	received := make(chan *jsonrpc.Request, 1)
	//nolint:exhaustruct_v5 // Use SDK defaults for the test client.
	client := mcp.NewClient(&mcp.Implementation{Name: "claude-code", Version: "test"}, nil)

	session, err := client.Connect(ctx, capture{transport: clientTransport, received: received}, nil)
	if err != nil {
		t.Fatal(err)
	}

	t.Cleanup(func() {
		closeErr := session.Close()
		if closeErr != nil {
			t.Error(closeErr)
		}

		// The test context ends before this cleanup runs, so the server may report that.
		serveErr := <-done
		if serveErr != nil && !errors.Is(serveErr, context.Canceled) {
			t.Error(serveErr)
		}
	})

	return session, received
}

func call(t *testing.T, session *mcp.ClientSession, tool string) {
	t.Helper()

	//nolint:exhaustruct_v5 // Only the tool name is needed.
	result, err := session.CallTool(t.Context(), &mcp.CallToolParams{Name: tool})
	if err != nil || result.IsError {
		t.Fatalf("call %s: %v %+v", tool, err, result)
	}
}

func TestServeChannelNotification(t *testing.T) {
	t.Parallel()

	session, received := connect(t, pingToolset("ping", map[string]string{"kind": "ping"}, "hello"))

	if _, ok := session.InitializeResult().Capabilities.Experimental[channel.Capability]; !ok {
		t.Fatalf("capabilities lack %s: %+v", channel.Capability, session.InitializeResult().Capabilities)
	}

	call(t, session, "ping")

	var got struct {
		Meta    map[string]string `json:"meta"`
		Content string            `json:"content"`
	}

	err := json.Unmarshal((<-received).Params, &got)
	if err != nil {
		t.Fatal(err)
	}

	if got.Meta["kind"] != "ping" || got.Content != "hello" {
		t.Fatalf("unexpected notification %+v", got)
	}
}

func TestNotifyClips(t *testing.T) {
	t.Parallel()

	// A multibyte character straddles the meta limit and must not be split.
	meta := strings.Repeat("a", channel.MaxMeta-1) + "é"
	session, received := connect(t,
		pingToolset("big", map[string]string{"long": meta, "short": "ok"}, strings.Repeat("b", channel.MaxContent+1)))
	call(t, session, "big")

	var got struct {
		Meta    map[string]string `json:"meta"`
		Content string            `json:"content"`
	}

	err := json.Unmarshal((<-received).Params, &got)
	if err != nil {
		t.Fatal(err)
	}

	if want := strings.Repeat("a", channel.MaxMeta-1); got.Meta["long"] != want || got.Meta["short"] != "ok" {
		t.Fatalf("meta not clipped to a whole character: %d bytes", len(got.Meta["long"]))
	}

	if len(got.Content) != channel.MaxContent {
		t.Fatalf("content has %d bytes, want %d", len(got.Content), channel.MaxContent)
	}
}

func TestSelect(t *testing.T) {
	t.Parallel()

	known := []channel.Toolset{{Name: "a", Register: nil}, {Name: "b", Register: nil}}

	got, err := channel.Select(known, []string{"b"})
	if err != nil || len(got) != 1 || got[0].Name != "b" {
		t.Fatalf("select b: %v %+v", err, got)
	}

	got, err = channel.Select(known, nil)
	if err != nil || len(got) != 2 {
		t.Fatalf("select all: %v %+v", err, got)
	}

	_, err = channel.Select(known, []string{"a", "c"})
	if err == nil || !strings.Contains(err.Error(), `unknown toolset "c"; known toolsets: a, b`) {
		t.Fatalf("select unknown: %v", err)
	}
}

func TestNotifyBeforeConnect(t *testing.T) {
	t.Parallel()

	err := new(channel.Notifier).Notify(t.Context(), nil, "")
	if err == nil {
		t.Fatal("notify without a connection succeeded")
	}
}
