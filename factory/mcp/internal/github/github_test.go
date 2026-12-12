// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package github_test

import (
	"context"
	"encoding/json"
	"log/slog"
	"slices"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/github"
)

const (
	wait        = 10 * time.Second
	pullRequest = "pull_request"
	checkRun    = "check_run"
	failure     = "failure"
)

// sent is one channel notification.
type sent struct {
	meta    map[string]string
	content string
}

// recorder is a Sender that reports each notification.
type recorder chan sent

func (r recorder) Notify(_ context.Context, meta map[string]string, content string) error {
	r <- sent{meta: meta, content: content}

	return nil
}

// check panics on an error, so that the analyzer knows a value that comes with it is set.
func check(err error) {
	if err != nil {
		panic(err)
	}
}

// sub returns a subscription.
func sub(event, action, repository, conclusion string) github.Subscription {
	return github.Subscription{Event: event, Action: action, Repository: repository, Conclusion: conclusion}
}

// stream starts an embedded JetStream server with the EVENTS stream and returns its client.
func stream(t *testing.T) jetstream.JetStream {
	t.Helper()

	srv, err := server.NewServer(&server.Options{Port: -1, JetStream: true, StoreDir: t.TempDir()})
	check(err)

	go srv.Start()

	t.Cleanup(srv.Shutdown)

	if !srv.ReadyForConnections(wait) {
		t.Fatal("server not ready")
	}

	conn, err := nats.Connect(srv.ClientURL())
	check(err)

	t.Cleanup(conn.Close)

	bus, err := jetstream.New(conn)
	check(err)

	if bus == nil {
		panic("no JetStream client")
	}

	_, err = bus.CreateStream(t.Context(), jetstream.StreamConfig{Name: "EVENTS", Subjects: []string{"events.>"}})
	check(err)

	return bus
}

// publish stores one GitHub envelope as the events service does: the body is the payload, a header names the event.
func publish(t *testing.T, bus jetstream.JetStream, event, body string) {
	t.Helper()

	msg := nats.NewMsg("events.github." + event)
	msg.Data = []byte(body)
	msg.Header.Set("Event-Name", event)

	_, err := bus.PublishMsg(t.Context(), msg)
	check(err)
}

func receive(t *testing.T, got recorder) sent {
	t.Helper()

	select {
	case note := <-got:
		return note
	case <-time.After(wait):
		t.Fatal("no notification")

		return sent{meta: nil, content: ""}
	}
}

// expectNone fails if a notification arrives within a second.
func expectNone(t *testing.T, got recorder) {
	t.Helper()

	select {
	case note := <-got:
		t.Errorf("unexpected notification %v", note)
	case <-time.After(time.Second):
	}
}

func TestPullRequestReachesSubscribedSession(t *testing.T) {
	t.Parallel()

	bus, got := stream(t), make(recorder, 4)
	toolset := github.New(bus, got, slog.New(slog.DiscardHandler), "session-1")

	server := mcp.NewServer(&mcp.Implementation{Name: "test", Version: "0"}, nil)
	toolset.Register(server, nil)

	serverEnd, clientEnd := mcp.NewInMemoryTransports()

	serverSession, err := server.Connect(t.Context(), serverEnd, nil)
	check(err)

	t.Cleanup(func() { _ = serverSession.Close() })

	client, err := mcp.NewClient(&mcp.Implementation{Name: "client", Version: "0"}, nil).
		Connect(t.Context(), clientEnd, nil)
	check(err)

	t.Cleanup(func() { _ = client.Close() })

	result, err := client.CallTool(t.Context(), &mcp.CallToolParams{
		Name:      "github_subscribe",
		Arguments: map[string]any{"event": pullRequest, "repository": "Owner/Repo"},
	})
	if err != nil || result.IsError {
		t.Fatalf("github_subscribe = %v, %v", result, err)
	}

	publish(t, bus, "push", `{"repository":{"full_name":"owner/repo"}}`)
	publish(t, bus, pullRequest, `{"action":"opened","repository":{"full_name":"owner/other"}}`)
	publish(t, bus, pullRequest, `{"action":"opened","repository":{"full_name":"owner/repo"},`+
		`"sender":{"login":"octo"},"pull_request":{"number":7,"title":"Add it","html_url":"https://example.test/7"}}`)

	note := receive(t, got)

	var content map[string]any

	err = json.Unmarshal([]byte(note.content), &content)
	if err != nil || content["event"] != pullRequest || content["number"] != 7.0 || content["title"] != "Add it" {
		t.Errorf("content = %s, %v", note.content, err)
	}

	if note.meta["event"] != pullRequest || note.meta["repository"] != "owner/repo" || note.meta["number"] != "7" {
		t.Errorf("meta = %v", note.meta)
	}

	expectNone(t, got)
}

func TestActionAndConclusionFilters(t *testing.T) {
	t.Parallel()

	bus, got := stream(t), make(recorder, 4)
	toolset := github.New(bus, got, slog.New(slog.DiscardHandler), "session-2")

	_, err := toolset.Subscribe(t.Context(), sub(checkRun, "completed", "", failure))
	check(err)

	publish(t, bus, checkRun, `{"action":"completed","check_run":{"conclusion":"success"}}`)
	publish(t, bus, checkRun, `{"action":"created","check_run":{"conclusion":"failure"}}`)
	publish(t, bus, checkRun, `{"action":"completed","check_run":{"conclusion":"failure"}}`)

	if note := receive(t, got); note.meta["conclusion"] != failure || note.meta["action"] != "completed" {
		t.Errorf("meta = %v", note.meta)
	}

	expectNone(t, got)
}

func TestUnsubscribe(t *testing.T) {
	t.Parallel()

	bus, got := stream(t), make(recorder, 4)
	toolset := github.New(bus, got, slog.New(slog.DiscardHandler), "session-3")
	issues := sub("issues", "", "", "")

	_, err := toolset.Unsubscribe(t.Context(), issues)
	if err == nil {
		t.Fatal("Unsubscribe() of an unknown subscription succeeded")
	}

	_, err = toolset.Subscribe(t.Context(), issues)
	check(err)

	active, err := toolset.Unsubscribe(t.Context(), issues)
	if err != nil || len(active.Subscriptions) != 0 {
		t.Fatalf("Unsubscribe() = %v, %v", active, err)
	}

	publish(t, bus, "issues", `{"action":"opened"}`)
	expectNone(t, got)
}

func TestRestartRestoresSubscriptionsBeforeBacklog(t *testing.T) {
	t.Parallel()

	bus, got := stream(t), make(recorder, 4)
	logger := slog.New(slog.DiscardHandler)
	first := github.New(bus, got, logger, "session-4")

	_, err := first.Subscribe(t.Context(), sub(pullRequest, "", "owner/repo", ""))
	check(err)

	_, err = first.Subscribe(t.Context(), sub(checkRun, "", "owner/repo", failure))
	check(err)

	first.Close()

	publish(t, bus, checkRun, `{"repository":{"full_name":"owner/repo"},"check_run":{"conclusion":"failure"}}`)
	publish(t, bus, pullRequest, `{"repository":{"full_name":"owner/repo"}}`)

	restarted := github.New(bus, got, logger, "session-4")

	active, err := restarted.Subscribe(t.Context(), sub(pullRequest, "", "owner/repo", ""))
	if err != nil || len(active.Subscriptions) != 2 {
		t.Fatalf("Subscribe() = %v, %v", active, err)
	}

	events := []string{receive(t, got).meta["event"], receive(t, got).meta["event"]}
	if !slices.Contains(events, checkRun) || !slices.Contains(events, pullRequest) {
		t.Errorf("events = %v", events)
	}

	expectNone(t, got)
}
