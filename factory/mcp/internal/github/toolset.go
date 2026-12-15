// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package github

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"log/slog"
	"strings"
	"sync/atomic"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"

	"github.com/tbhb-dev/tbhbdev/factory/mcp/internal/channel"
)

const (
	headerProvider   = "Event-Provider"
	headerEventName  = "Event-Name"
	headerDelivery   = "Event-Delivery"
	headerReceivedAt = "Event-Received-At"
	subjectPrefix    = "events.github."
	redeliverDelay   = 50 * time.Millisecond
)

var errEmptySessionKey = errors.New("session key must not be empty")

// Config holds what a GitHub Toolset needs to consume envelopes for one session.
type Config struct {
	JetStream  jetstream.JetStream
	Logger     *slog.Logger
	SessionKey string
}

// Toolset serves the GitHub subscribe and unsubscribe tools and delivers matching JetStream envelopes.
type Toolset struct {
	consumer jetstream.Consumer
	logger   *slog.Logger
	store    *Store
	notifier atomic.Pointer[channel.Notifier]
}

type subscriptionsResult struct {
	Subscriptions []Subscription `json:"subscriptions"`
}

// NewToolset creates or updates the durable JetStream consumer for cfg.SessionKey and returns a Toolset.
func NewToolset(ctx context.Context, cfg Config) (*Toolset, error) {
	if cfg.SessionKey == "" {
		return nil, errEmptySessionKey
	}

	consumerCfg := new(jetstream.ConsumerConfig)
	consumerCfg.Durable, consumerCfg.FilterSubject = ConsumerName(cfg.SessionKey), FilterSubject
	consumerCfg.AckPolicy, consumerCfg.DeliverPolicy = jetstream.AckExplicitPolicy, jetstream.DeliverNewPolicy

	consumer, err := cfg.JetStream.CreateOrUpdateConsumer(ctx, StreamName, *consumerCfg)
	if err != nil {
		return nil, fmt.Errorf("create github consumer: %w", err)
	}

	return &Toolset{
		consumer: consumer, logger: cfg.Logger, store: NewStore(), notifier: atomic.Pointer[channel.Notifier]{},
	}, nil
}

// ChannelToolset returns the channel.Toolset that registers the GitHub MCP tools.
func (t *Toolset) ChannelToolset() channel.Toolset {
	return channel.Toolset{Name: ToolsetName, Register: t.register}
}

// Run consumes GitHub envelopes from JetStream and forwards matches until ctx is canceled.
func (t *Toolset) Run(ctx context.Context) error {
	consumeCtx, err := t.consumer.Consume(
		func(msg jetstream.Msg) { t.handleMessage(ctx, msg) },
		jetstream.ConsumeErrHandler(func(_ jetstream.ConsumeContext, consumeErr error) {
			t.logger.WarnContext(ctx, "github consumer error", "error", consumeErr)
		}),
	)
	if err != nil {
		return fmt.Errorf("consume github events: %w", err)
	}

	<-ctx.Done()
	consumeCtx.Stop()
	<-consumeCtx.Closed()

	return nil
}

func (t *Toolset) register(server *mcp.Server, notifier *channel.Notifier) {
	t.notifier.Store(notifier)
	addSubTool(server, "subscribe", "Subscribe to GitHub webhook events.", t.store.Subscribe)
	addSubTool(server, "unsubscribe", "Remove a GitHub webhook event subscription.", t.store.Unsubscribe)
}

func addSubTool(server *mcp.Server, name, description string, apply func(Subscription) ([]Subscription, error)) {
	tool := new(mcp.Tool)
	tool.Name, tool.Description = name, description

	mcp.AddTool(server, tool, func(
		_ context.Context, _ *mcp.CallToolRequest, input Subscription,
	) (*mcp.CallToolResult, subscriptionsResult, error) {
		subs, err := apply(input)
		if err != nil {
			return nil, subscriptionsResult{Subscriptions: nil}, err
		}

		if subs == nil {
			subs = []Subscription{}
		}

		return nil, subscriptionsResult{Subscriptions: subs}, nil
	})
}

func (t *Toolset) handleMessage(ctx context.Context, msg jetstream.Msg) {
	headers, payload := msg.Headers(), msg.Data()
	event := cmp.Or(headers.Get(headerEventName), strings.TrimPrefix(msg.Subject(), subjectPrefix))

	meta, matched := t.store.match(event, payload)
	if !matched {
		t.logErr(ctx, "ack", msg.Ack())

		return
	}

	compacted, err := Compact(payload)
	if err != nil {
		t.logger.WarnContext(ctx, "compact github payload", "event", event, "error", err)
		t.logErr(ctx, "ack", msg.Ack())

		return
	}

	notifier := t.notifier.Load()
	if notifier == nil {
		t.logErr(ctx, "nak", msg.NakWithDelay(redeliverDelay))

		return
	}

	err = notifier.Notify(ctx, notificationMeta(headers, meta), string(compacted))
	if err != nil {
		t.logger.WarnContext(ctx, "send github notification", "event", event, "error", err)
		t.logErr(ctx, "nak", msg.NakWithDelay(redeliverDelay))

		return
	}

	t.logErr(ctx, "ack", msg.Ack())
}

func notificationMeta(headers nats.Header, meta eventMeta) map[string]string {
	out := map[string]string{"provider": cmp.Or(headers.Get(headerProvider), githubProvider), "event": meta.event}
	for key, val := range map[string]string{
		"repository": meta.repository, "action": meta.action,
		"delivery": headers.Get(headerDelivery), "received_at": headers.Get(headerReceivedAt),
	} {
		if val != "" {
			out[key] = val
		}
	}

	return out
}

func (t *Toolset) logErr(ctx context.Context, op string, err error) {
	if err != nil {
		t.logger.WarnContext(ctx, op+" github message", "error", err)
	}
}
