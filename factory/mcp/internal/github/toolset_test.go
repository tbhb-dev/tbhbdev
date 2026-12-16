// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package github_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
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
	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/github"
)

const (
	testTimeout    = 10 * time.Second
	notifyBuf      = 4
	largeItemCount = 80
	largeItemBytes = 1024
	keyEvent       = "event"
	keyRepo        = "repository"
	keyAction      = "action"
	subTool        = "subscribe"
)

type testJetStream struct{ bus jetstream.JetStream }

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

func startJetStream(t *testing.T) testJetStream {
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

	return testJetStream{bus: bus}
}

func connectSession(t *testing.T, toolset *github.Toolset) (*mcp.ClientSession, <-chan *jsonrpc.Request) {
	t.Helper()

	ctx, cancel := context.WithTimeout(t.Context(), testTimeout)
	serverTransport, clientTransport := mcp.NewInMemoryTransports()
	serveDone, runDone := make(chan error, 1), make(chan error, 1)

	go func() {
		serveDone <- channel.Serve(
			ctx, slog.New(slog.DiscardHandler), serverTransport, "test", []channel.Toolset{toolset.ChannelToolset()},
		)
	}()

	received := make(chan *jsonrpc.Request, notifyBuf)
	client := mcp.NewClient(&mcp.Implementation{Name: "claude-code", Version: "test"}, nil)

	session, err := client.Connect(ctx, capture{transport: clientTransport, received: received}, nil)
	if err != nil {
		cancel()
		t.Fatal(err)
	}

	go func() { runDone <- toolset.Run(ctx) }()

	t.Cleanup(func() {
		cancel()

		closeErr := session.Close()
		if closeErr != nil {
			t.Error(closeErr)
		}

		for _, errCh := range []chan error{serveDone, runDone} {
			doneErr := <-errCh
			if doneErr != nil && !errors.Is(doneErr, context.Canceled) {
				t.Error(doneErr)
			}
		}
	})

	return session, received
}

func publishEnvelope(t *testing.T, bus jetstream.JetStream, event, delivery, payload string) {
	t.Helper()

	msg := new(nats.Msg)
	msg.Subject, msg.Data = "events.github."+event, []byte(payload)
	msg.Header = nats.Header{
		"Event-Provider": {github.ToolsetName}, "Event-Name": {event},
		"Event-Delivery": {delivery}, "Event-Received-At": {"2026-12-14T00:00:00Z"},
	}

	_, err := bus.PublishMsg(t.Context(), msg)
	must(t, err)
}

func callTool(t *testing.T, session *mcp.ClientSession, name string, args map[string]any, wantErr bool) {
	t.Helper()

	params := new(mcp.CallToolParams)
	params.Name, params.Arguments = name, args

	result, err := session.CallTool(t.Context(), params)
	if err != nil || result == nil {
		t.Fatalf("call %s: %v %v", name, err, result)

		return
	}

	if result.IsError != wantErr {
		t.Fatalf("call %s IsError = %v, want %v: %+v", name, result.IsError, wantErr, result.Content)
	}
}

func readNotification(t *testing.T, received <-chan *jsonrpc.Request) (map[string]string, string) {
	t.Helper()

	select {
	case req := <-received:
		var got struct {
			Meta    map[string]string `json:"meta"`
			Content string            `json:"content"`
		}

		must(t, json.Unmarshal(req.Params, &got))

		return got.Meta, got.Content
	case <-time.After(testTimeout):
		t.Fatal("timed out waiting for channel notification")

		return nil, ""
	}
}

func TestGitHubToolsetJetStreamDelivery(t *testing.T) {
	t.Parallel()

	env := startJetStream(t)
	badCfg := github.Config{JetStream: env.bus, Logger: slog.New(slog.DiscardHandler), SessionKey: ""}

	_, err := github.NewToolset(t.Context(), badCfg)
	if err == nil {
		t.Fatal("expected error for empty session key")
	}

	toolset, err := github.NewToolset(
		t.Context(), github.Config{JetStream: env.bus, Logger: slog.New(slog.DiscardHandler), SessionKey: "session-a"},
	)
	must(t, err)

	consumer, err := env.bus.Consumer(t.Context(), github.StreamName, github.ConsumerName("session-a"))
	if err != nil || consumer == nil {
		t.Fatalf("lookup consumer: %v", err)

		return
	}

	info := consumer.CachedInfo()
	if info == nil || info.Config.FilterSubject != github.FilterSubject {
		t.Fatalf("unexpected consumer info %+v", info)
	}

	session, received := connectSession(t, toolset)
	verifyPRDelivery(t, env.bus, session, received)

	callTool(t, session, subTool, map[string]any{keyEvent: evPR, keyRepo: "bad"}, true)

	checkArgs := map[string]any{
		keyEvent: evCheck, keyRepo: repo, keyAction: []string{"completed"},
		"conclusion": []string{"failure"}, "name": ciName,
	}
	callTool(t, session, subTool, checkArgs, false)

	checkBase := `{"action":"completed","repository":{"full_name":"tbhb-dev/tbhbdev"},`
	publishEnvelope(t, env.bus, evCheck, "del-ok", checkBase+`"check_run":{"name":"ci","conclusion":"success"}}`)

	prItem := `{"number":1,"head":{"ref":"` + strings.Repeat("x", largeItemBytes) + `"}}`
	largeCheck := checkBase + `"check_run":{"name":"ci","conclusion":"failure","pull_requests":[` +
		strings.Repeat(prItem+",", largeItemCount-1) + prItem + `]}}`
	publishEnvelope(t, env.bus, evCheck, "del-large", largeCheck)

	checkMeta, checkContent := readNotification(t, received)
	if checkMeta[keyEvent] != evCheck || checkMeta["delivery"] != "del-large" ||
		len(checkContent) != channel.MaxContent {
		t.Fatalf("unexpected clipped notification: meta=%v contentLen=%d", checkMeta, len(checkContent))
	}

	callTool(t, session, "unsubscribe", checkArgs, false)
	publishEnvelope(t, env.bus, evCheck, "del-unsub", checkBase+`"check_run":{"name":"ci","conclusion":"failure"}}`)
	publishEnvelope(t, env.bus, evPR, "del-pr", `{"action":"opened","repository":{"full_name":"tbhb-dev/tbhbdev"}}`)

	nextMeta, _ := readNotification(t, received)
	if nextMeta[keyEvent] != evPR || nextMeta["delivery"] != "del-pr" {
		t.Fatalf("expected pull_request after unsubscribe, got %v", nextMeta)
	}
}

func verifyPRDelivery(
	t *testing.T, bus jetstream.JetStream, session *mcp.ClientSession, received <-chan *jsonrpc.Request,
) {
	t.Helper()

	callTool(t, session, subTool, map[string]any{keyEvent: evPR, keyRepo: repo, keyAction: []string{actOpen}}, false)
	publishEnvelope(t, bus, evPR, "del-skip", `{"action":"closed","repository":{"full_name":"tbhb-dev/tbhbdev"}}`)

	prPayload := `{"action":"opened","node_id":"N1","commits_url":"https://api",` +
		`"sender":{"login":"octo","type":"User","avatar_url":"https://a"},"repository":{"full_name":"` + repo +
		`","id":1},"pull_request":{"title":"fix","locked":true,"milestone":{"title":"m1"},` +
		`"html_url":"https://h","head":{"repo":{"full_name":"` + repo + `","id":1}}},"body":"hello"}`
	publishEnvelope(t, bus, evPR, "del-1", prPayload)

	meta, content := readNotification(t, received)
	wantMeta := map[string]string{
		"provider": github.ToolsetName, keyEvent: evPR, keyRepo: repo, keyAction: actOpen,
		"delivery": "del-1", "received_at": "2026-12-14T00:00:00Z",
	}

	if !maps.Equal(meta, wantMeta) {
		t.Fatalf("meta = %v, want %v", meta, wantMeta)
	}

	if strings.Contains(content, "node_id") || strings.Contains(content, "commits_url") ||
		strings.Contains(content, "avatar_url") || strings.Contains(content, `"id":1`) ||
		strings.Contains(content, `"locked"`) || strings.Contains(content, `"milestone"`) ||
		!strings.Contains(content, `"title":"fix"`) || !strings.Contains(content, `"html_url":"https://h"`) {
		t.Fatalf("unexpected compacted content: %s", content)
	}
}
