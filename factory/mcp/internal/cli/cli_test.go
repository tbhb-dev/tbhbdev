// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"maps"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/channel"
	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/cli"
	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/github"
)

const (
	testTimeout   = 10 * time.Second
	evPullRequest = "pull_request"
)

type testJetStream struct {
	bus jetstream.JetStream
	url string
}

type nopWriteCloser struct{ io.Writer }

func (nopWriteCloser) Close() error { return nil }

type captureTransport struct {
	transport mcp.Transport
	received  chan<- *jsonrpc.Request
}

func (c captureTransport) Connect(ctx context.Context) (mcp.Connection, error) {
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

	if request, ok := msg.(*jsonrpc.Request); ok && request.Method == channel.Method {
		c.received <- request
	}

	return msg, nil
}

func must(t *testing.T, err error) {
	t.Helper()

	if err != nil {
		t.Fatal(err)
	}
}

func noEnv(string) string { return "" }

func TestRunRefusesBadInput(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name    string
		message string
		args    []string
		want    int
	}{
		{name: "unknown flag", message: "flag provided but not defined", args: []string{"--nope"}, want: 2},
		{
			name:    "no nats url",
			message: "needs a session key and a NATS URL",
			args:    []string{"--session-key", "a"},
			want:    1,
		},
		{name: "no session key", message: "needs a session key", args: []string{"--nats-url", "nats://x"}, want: 1},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			var stderr bytes.Buffer

			got := cli.Run(
				t.Context(), test.args, io.NopCloser(strings.NewReader("")),
				nopWriteCloser{Writer: io.Discard}, &stderr, noEnv,
			)
			if got != test.want || !strings.Contains(stderr.String(), test.message) {
				t.Fatalf("Run = %d, stderr %q; want %d containing %q", got, stderr.String(), test.want, test.message)
			}
		})
	}
}

func TestRunServesGitHubEventsOverStdio(t *testing.T) {
	t.Parallel()

	env := startEmbeddedJetStream(t)
	ctx, cancel := context.WithTimeout(t.Context(), testTimeout)
	t.Cleanup(cancel)

	clientInR, clientInW := io.Pipe()
	serverOutR, serverOutW := io.Pipe()

	var stderr bytes.Buffer

	exitCode := make(chan int, 1)

	go func() {
		envMap := map[string]string{"TBHBDEV_MCP_NATS_URL": env.url, "TBHBDEV_MCP_SESSION_KEY": "stdio-session"}
		exitCode <- cli.Run(ctx, nil, clientInR, serverOutW, &stderr, func(k string) string { return envMap[k] })
	}()

	received := make(chan *jsonrpc.Request, 1)
	client := mcp.NewClient(&mcp.Implementation{Name: "claude-code", Version: "test"}, nil)
	session, err := client.Connect(ctx, captureTransport{
		transport: &mcp.IOTransport{Reader: serverOutR, Writer: clientInW}, received: received,
	}, nil)
	must(t, err)

	if _, ok := session.InitializeResult().Capabilities.Experimental[channel.Capability]; !ok {
		t.Fatalf("missing %s capability", channel.Capability)
	}

	res, err := session.CallTool(t.Context(), &mcp.CallToolParams{
		Name: "subscribe",
		Arguments: map[string]any{
			"event": evPullRequest, "repository": "tbhb-dev/tbhbdev", "action": []string{"opened"},
		},
	})
	if err != nil || res == nil || res.IsError {
		t.Fatalf("subscribe failed: %v %+v", err, res)
	}

	msg := new(nats.Msg)
	msg.Subject = "events.github.pull_request"
	msg.Data = []byte(`{"action":"opened","number":7,"repository":{"full_name":"tbhb-dev/tbhbdev"},` +
		`"pull_request":{"number":7,"title":"feat","locked":true,"html_url":"https://h"},` +
		`"sender":{"login":"octo","type":"User"}}`)
	msg.Header = nats.Header{
		"Event-Provider": {"github"}, "Event-Name": {evPullRequest},
		"Event-Delivery": {"del-stdio-1"}, "Event-Received-At": {"2026-12-16T00:00:00Z"},
	}

	_, err = env.bus.PublishMsg(t.Context(), msg)
	must(t, err)

	select {
	case req := <-received:
		var got struct {
			Meta    map[string]string `json:"meta"`
			Content string            `json:"content"`
		}

		must(t, json.Unmarshal(req.Params, &got))

		wantMeta := map[string]string{
			"provider": "github", "event": evPullRequest, "repository": "tbhb-dev/tbhbdev",
			"action": "opened", "delivery": "del-stdio-1", "received_at": "2026-12-16T00:00:00Z",
		}
		if !maps.Equal(got.Meta, wantMeta) || strings.Contains(got.Content, `"locked"`) ||
			!strings.Contains(got.Content, `"title":"feat"`) {
			t.Fatalf("unexpected notification: meta=%v content=%s", got.Meta, got.Content)
		}
	case <-time.After(testTimeout):
		t.Fatal("timed out waiting for stdio channel notification")
	}

	must(t, session.Close())

	if got := <-exitCode; got != 0 {
		t.Fatalf("cli.Run exited %d, stderr=%q", got, stderr.String())
	}
}

func startEmbeddedJetStream(t *testing.T) testJetStream {
	t.Helper()

	opts := new(server.Options)
	opts.Host, opts.Port, opts.JetStream, opts.StoreDir = "127.0.0.1", -1, true, t.TempDir()

	srv, err := server.NewServer(opts)
	must(t, err)

	go srv.Start()

	if !srv.ReadyForConnections(testTimeout) {
		t.Fatal("nats server not ready")
	}

	t.Cleanup(srv.Shutdown)

	conn, err := nats.Connect(srv.ClientURL())
	must(t, err)
	t.Cleanup(conn.Close)

	bus, err := jetstream.New(conn)
	must(t, err)

	if bus == nil {
		panic("nil jetstream")
	}

	streamCfg := new(jetstream.StreamConfig)
	streamCfg.Name, streamCfg.Storage = github.StreamName, jetstream.FileStorage
	streamCfg.Subjects = []string{"events.>"}

	_, err = bus.CreateStream(t.Context(), *streamCfg)
	must(t, err)

	return testJetStream{bus: bus, url: srv.ClientURL()}
}
