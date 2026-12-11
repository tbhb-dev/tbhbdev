// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// capture reports the channel notifications that reach the client.
type capture struct {
	transport mcp.Transport
	received  chan<- *jsonrpc.Request
}

func (c capture) Connect(ctx context.Context) (mcp.Connection, error) {
	conn, err := c.transport.Connect(ctx)
	if err != nil {
		return nil, fmt.Errorf("connect test transport: %w", err)
	}

	return captureConn{Connection: conn, received: c.received}, nil
}

type captureConn struct {
	mcp.Connection

	received chan<- *jsonrpc.Request
}

func (c captureConn) Read(ctx context.Context) (jsonrpc.Message, error) {
	msg, err := c.Connection.Read(ctx)
	if err != nil {
		return nil, fmt.Errorf("read test connection: %w", err)
	}

	if request, ok := msg.(*jsonrpc.Request); ok && request.Method == "notifications/claude/channel" {
		c.received <- request
	}

	return msg, nil
}

func TestEscalationsToolsetNotifiesAPage(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	coordDir := t.TempDir()

	inbox := []byte(`{"id":1,"class":"page","summary":"loop cannot take work"}` + "\n")

	err := os.WriteFile(filepath.Join(coordDir, "session-inbox.jsonl"), inbox, 0o600)
	if err != nil {
		t.Fatal(err)
	}

	serverTransport, clientTransport := mcp.NewInMemoryTransports()
	exit := make(chan int, 1)
	cfg := settings{
		Transport: serverTransport, CoordDir: coordDir, StateDir: filepath.Join(t.TempDir(), "state"),
		Interval: 10 * time.Millisecond,
	}

	go func() { exit <- run(ctx, []string{"--toolset", "escalations"}, new(bytes.Buffer), cfg) }()

	received := make(chan *jsonrpc.Request, 1)
	client := mcp.NewClient(&mcp.Implementation{Name: "claude-code", Version: "test"}, nil)

	session, err := client.Connect(ctx, capture{transport: clientTransport, received: received}, nil)
	if err != nil {
		t.Fatal(err)
	}

	if _, ok := session.InitializeResult().Capabilities.Experimental["claude/channel"]; !ok {
		t.Fatalf("capabilities lack claude/channel: %+v", session.InitializeResult().Capabilities)
	}

	var got struct {
		Meta    map[string]string `json:"meta"`
		Content string            `json:"content"`
	}

	err = json.Unmarshal((<-received).Params, &got)
	if err != nil {
		t.Fatal(err)
	}

	if got.Meta["class"] != "page" || got.Meta["ids"] != "1" ||
		!strings.Contains(got.Content, "loop cannot take work") {
		t.Fatalf("unexpected notification %+v", got)
	}

	err = session.Close()
	if err != nil {
		t.Fatal(err)
	}

	if code := <-exit; code != 0 {
		t.Fatalf("exit %d", code)
	}
}

func TestUnknownToolsetExitsWithStatus2AndNamesTheKnownOnes(t *testing.T) {
	t.Parallel()

	stderr := new(bytes.Buffer)

	code := run(t.Context(), []string{"--toolset", "escalations,nope"}, stderr, settings{
		Transport: nil, CoordDir: t.TempDir(), StateDir: t.TempDir(), Interval: time.Second,
	})
	if code != 2 || !strings.Contains(stderr.String(), `"nope"; known toolsets: escalations`) {
		t.Fatalf("exit %d, stderr %q", code, stderr)
	}
}
