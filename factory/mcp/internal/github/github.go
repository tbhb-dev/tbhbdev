// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package github reads GitHub event envelopes from the EVENTS stream of
// JetStream and sends each one that matches a session subscription as a
// channel notification.
package github

import (
	"cmp"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/nats-io/nats.go/jetstream"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/channel"
)

const (
	streamName    = "EVENTS"
	subject       = "events.github.*"
	eventHeader   = "Event-Name"
	notifyTimeout = 10 * time.Second
	// subscriptionsKey names the consumer metadata that holds the subscriptions as JSON.
	subscriptionsKey = "subscriptions"
)

// errUnknownSubscription is returned, wrapped with the active subscriptions, for one that is not active.
var errUnknownSubscription = errors.New("unknown subscription")

// Subscription selects events. An empty field matches any value.
type Subscription struct {
	Event      string `json:"event,omitempty"      jsonschema:"GitHub event name, such as pull_request"`
	Action     string `json:"action,omitempty"     jsonschema:"payload action, such as opened"`
	Repository string `json:"repository,omitempty" jsonschema:"full repository name, such as owner/name"`
	Conclusion string `json:"conclusion,omitempty" jsonschema:"check or workflow conclusion, such as failure"`
}

// Active lists the subscriptions of a session.
type Active struct {
	Subscriptions []Subscription `json:"subscriptions"`
}

// Sender sends one channel notification; *channel.Notifier is one.
type Sender interface {
	Notify(ctx context.Context, meta map[string]string, content string) error
}

// Toolset subscribes one session key to GitHub events through a durable consumer named for the key.
// The consumer starts at the first subscription, keeps the subscriptions in its metadata,
// and resumes after the last acknowledged event with the subscriptions restored.
type Toolset struct {
	js      jetstream.JetStream
	sender  Sender
	logger  *slog.Logger
	consume jetstream.ConsumeContext
	durable string
	subs    []Subscription
	mu      sync.Mutex
}

// New returns a Toolset that reads through js and sends through sender for the session key.
func New(js jetstream.JetStream, sender Sender, logger *slog.Logger, key string) *Toolset {
	sum := sha256.Sum256([]byte(key))

	return &Toolset{
		js: js, sender: sender, logger: logger, consume: nil,
		durable: "mcp-github-" + hex.EncodeToString(sum[:8]), subs: nil, mu: sync.Mutex{},
	}
}

// Register adds the github_subscribe and github_unsubscribe tools to the server.
func (t *Toolset) Register(server *mcp.Server, _ *channel.Notifier) {
	for _, tool := range []struct {
		call        func(context.Context, Subscription) (Active, error)
		name        string
		description string
	}{
		{t.Subscribe, "github_subscribe", "Send each matching GitHub event as a channel notification"},
		{t.Unsubscribe, "github_unsubscribe", "Stop sending the GitHub events of one subscription"},
	} {
		mcp.AddTool(server, &mcp.Tool{Name: tool.name, Description: tool.description},
			func(ctx context.Context, _ *mcp.CallToolRequest, sub Subscription) (*mcp.CallToolResult, Active, error) {
				active, err := tool.call(ctx, sub)

				return nil, active, err
			})
	}
}

// Subscribe adds the subscription, starts the consumer if none runs, and returns the active subscriptions.
// The subscriptions are stored with the durable consumer. The first Subscribe of a process restores the stored ones
// before the consumer reads, so that a restart does not acknowledge the backlog of a subscription not yet renewed.
func (t *Toolset) Subscribe(ctx context.Context, sub Subscription) (Active, error) {
	t.mu.Lock()
	defer t.mu.Unlock()

	subs := slices.Clone(t.subs)

	if t.consume == nil {
		stored, err := t.stored(ctx)
		if err != nil {
			return Active{}, err
		}

		subs = stored
	}

	if !slices.Contains(subs, sub) {
		subs = append(subs, sub)
	}

	err := t.store(ctx, subs)
	if err != nil {
		return Active{}, err
	}

	if t.consume == nil {
		var consumer jetstream.Consumer

		consumer, err = t.js.Consumer(ctx, streamName, t.durable)
		if err != nil {
			return Active{}, fmt.Errorf("read consumer %s: %w", t.durable, err)
		}

		t.consume, err = consumer.Consume(t.handle)
		if err != nil {
			return Active{}, fmt.Errorf("consume %s: %w", t.durable, err)
		}
	}

	t.subs = subs

	return Active{Subscriptions: slices.Clone(t.subs)}, nil
}

// Unsubscribe removes the subscription and stops the consumer when none is left.
// It refuses an unknown subscription and returns the active ones.
func (t *Toolset) Unsubscribe(ctx context.Context, sub Subscription) (Active, error) {
	t.mu.Lock()
	defer t.mu.Unlock()

	n := slices.Index(t.subs, sub)
	if n < 0 {
		return Active{}, fmt.Errorf("%w %+v; active: %+v", errUnknownSubscription, sub, t.subs)
	}

	subs := slices.Delete(slices.Clone(t.subs), n, n+1)

	err := t.store(ctx, subs)
	if err != nil {
		return Active{}, err
	}

	t.subs = subs
	if len(t.subs) == 0 {
		t.consume.Stop()
		t.consume = nil
	}

	return Active{Subscriptions: slices.Clone(t.subs)}, nil
}

// Close stops reading and keeps the stored subscriptions for the next process of the session.
func (t *Toolset) Close() {
	t.mu.Lock()
	defer t.mu.Unlock()

	if t.consume != nil {
		t.consume.Stop()
		t.consume = nil
	}

	t.subs = nil
}

// stored returns the subscriptions that the durable consumer holds, none when it does not exist.
func (t *Toolset) stored(ctx context.Context) ([]Subscription, error) {
	consumer, err := t.js.Consumer(ctx, streamName, t.durable)
	if errors.Is(err, jetstream.ErrConsumerNotFound) {
		return nil, nil
	}

	if err != nil {
		return nil, fmt.Errorf("read consumer %s: %w", t.durable, err)
	}

	info, err := consumer.Info(ctx)
	if err != nil {
		return nil, fmt.Errorf("read consumer %s: %w", t.durable, err)
	}

	raw := info.Config.Metadata[subscriptionsKey]
	if raw == "" {
		return nil, nil
	}

	var subs []Subscription

	err = json.Unmarshal([]byte(raw), &subs)
	if err != nil {
		return nil, fmt.Errorf("decode stored subscriptions of %s: %w", t.durable, err)
	}

	return subs, nil
}

// store creates or updates the durable consumer with the subscriptions in its metadata.
func (t *Toolset) store(ctx context.Context, subs []Subscription) error {
	raw, err := json.Marshal(subs)
	if err != nil {
		return fmt.Errorf("encode subscriptions: %w", err)
	}

	_, err = t.js.CreateOrUpdateConsumer(ctx, streamName, jetstream.ConsumerConfig{
		Durable: t.durable, FilterSubject: subject,
		AckPolicy: jetstream.AckExplicitPolicy, DeliverPolicy: jetstream.DeliverNewPolicy,
		Metadata: map[string]string{subscriptionsKey: string(raw)},
	})
	if err != nil {
		return fmt.Errorf("store consumer %s: %w", t.durable, err)
	}

	return nil
}

// item is the part of a pull request or issue that the notification keeps.
type item struct {
	Title  string `json:"title"`
	URL    string `json:"html_url"`
	Number int    `json:"number"`
}

// payload is the part of a GitHub payload that matching and the notification read.
type payload struct {
	Repository struct {
		FullName string `json:"full_name"`
	} `json:"repository"`
	Sender struct {
		Login string `json:"login"`
	} `json:"sender"`
	PullRequest *item  `json:"pull_request"`
	Issue       *item  `json:"issue"`
	Action      string `json:"action"`
	// The check and workflow objects each carry a conclusion.
	CheckRun    conclusion `json:"check_run"`
	CheckSuite  conclusion `json:"check_suite"`
	WorkflowRun conclusion `json:"workflow_run"`
	WorkflowJob conclusion `json:"workflow_job"`
}

type conclusion struct {
	Conclusion string `json:"conclusion"`
}

// compact is the notification content.
type compact struct {
	Event      string `json:"event"`
	Action     string `json:"action,omitempty"`
	Repository string `json:"repository,omitempty"`
	Conclusion string `json:"conclusion,omitempty"`
	Sender     string `json:"sender,omitempty"`
	Title      string `json:"title,omitempty"`
	URL        string `json:"url,omitempty"`
	Number     int    `json:"number,omitempty"`
}

// handle sends one notification for a message that a subscription matches, then acknowledges it.
// A failed send leaves the message for redelivery; a message that is not valid JSON is acknowledged and dropped.
func (t *Toolset) handle(msg jetstream.Msg) {
	var body payload

	err := json.Unmarshal(msg.Data(), &body)
	if err != nil {
		t.logger.Warn("drop github event that is not JSON", "subject", msg.Subject(), "error", err)
		t.finish(msg, msg.Ack)

		return
	}

	event := compact{
		Event: msg.Headers().Get(eventHeader), Action: body.Action, Repository: body.Repository.FullName,
		Conclusion: cmp.Or(
			body.CheckRun.Conclusion,
			body.CheckSuite.Conclusion,
			body.WorkflowRun.Conclusion,
			body.WorkflowJob.Conclusion,
		),
		Sender: body.Sender.Login, Number: 0, Title: "", URL: "",
	}

	if found := cmp.Or(body.PullRequest, body.Issue); found != nil {
		event.Number, event.Title, event.URL = found.Number, found.Title, found.URL
	}

	t.mu.Lock()
	matched := slices.ContainsFunc(t.subs, event.matches)
	t.mu.Unlock()

	if !matched {
		t.finish(msg, msg.Ack)

		return
	}

	content, err := json.Marshal(event)
	if err != nil {
		t.logger.Error("encode github event", "error", err)
		t.finish(msg, msg.Nak)

		return
	}

	meta := map[string]string{
		"source": "github", "event": event.Event, "action": event.Action,
		"repository": event.Repository, "conclusion": event.Conclusion,
	}
	if event.Number > 0 {
		meta["number"] = strconv.Itoa(event.Number)
	}

	ctx, cancel := context.WithTimeout(context.Background(), notifyTimeout)
	defer cancel()

	err = t.sender.Notify(ctx, meta, string(content))
	if err != nil {
		t.logger.Error("send github event", "error", err)
		t.finish(msg, msg.Nak)

		return
	}

	t.finish(msg, msg.Ack)
}

// finish settles the message and logs a failure.
func (t *Toolset) finish(msg jetstream.Msg, settle func() error) {
	err := settle()
	if err != nil {
		t.logger.Warn("settle github event", "subject", msg.Subject(), "error", err)
	}
}

// matches reports whether the event is one that sub selects.
func (e compact) matches(sub Subscription) bool {
	return (sub.Event == "" || sub.Event == e.Event) &&
		(sub.Action == "" || sub.Action == e.Action) &&
		(sub.Repository == "" || strings.EqualFold(sub.Repository, e.Repository)) &&
		(sub.Conclusion == "" || sub.Conclusion == e.Conclusion)
}
