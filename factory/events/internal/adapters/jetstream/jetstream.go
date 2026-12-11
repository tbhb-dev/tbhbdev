// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package jetstream stores each event once in the EVENTS stream of JetStream.
package jetstream

import (
	"context"
	"errors"
	"fmt"
	"time"

	"github.com/nats-io/nats.go"

	natsjs "github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/health"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/intake"
)

const (
	publishTimeout = 5 * time.Second
	replicas       = 3
	maxAge         = 30 * 24 * time.Hour
	dedupeWindow   = 7 * 24 * time.Hour
	maxMsgSize     = 1 << 20
	// The server charges each cap once per replica against the account limit
	// of 28 GiB: 3 * (8 + 1 GiB) + 3 * 256 MiB is 27.75 GiB.
	eventsBytes = 8 << 30
	parkedBytes = 1 << 30
	stateBytes  = 256 << 20
)

// Connect connects to the server and keeps state ready while the connection is up.
func Connect(url string, state *health.State) (*nats.Conn, error) {
	conn, err := nats.Connect(url,
		nats.MaxReconnects(-1),
		nats.DisconnectErrHandler(func(*nats.Conn, error) { state.SetReady(false) }),
		nats.ReconnectHandler(func(*nats.Conn) { state.SetReady(true) }),
		nats.ClosedHandler(func(*nats.Conn) { state.SetReady(false) }),
	)
	if err != nil {
		return nil, fmt.Errorf("connect to NATS: %w", err)
	}

	state.SetReady(true)

	return conn, nil
}

// Provision creates the EVENTS and PARKED streams and the events-state bucket.
func Provision(ctx context.Context, bus natsjs.JetStream) error {
	streams := []natsjs.StreamConfig{
		{
			Name: "EVENTS", Subjects: []string{"events.>"}, MaxBytes: eventsBytes, MaxMsgSize: maxMsgSize,
			Duplicates: dedupeWindow, AllowDirect: true, DenyDelete: true, DenyPurge: true,
		},
		{Name: "PARKED", Subjects: []string{"parked.>"}, MaxBytes: parkedBytes, MaxMsgSize: maxMsgSize},
	}

	for _, config := range streams {
		config.Storage = natsjs.FileStorage
		config.Replicas = replicas
		config.MaxAge = maxAge
		config.Compression = natsjs.S2Compression

		_, err := bus.CreateOrUpdateStream(ctx, config)
		if err != nil {
			return fmt.Errorf("create stream %s: %w", config.Name, err)
		}
	}

	_, err := bus.CreateOrUpdateKeyValue(ctx, natsjs.KeyValueConfig{
		Bucket: "events-state", Storage: natsjs.FileStorage, Replicas: replicas, MaxBytes: stateBytes, History: 1,
	})
	if err != nil {
		return fmt.Errorf("create bucket events-state: %w", err)
	}

	return nil
}

// Store returns the intake store that publishes each event with its delivery
// key as the message ID and its body hash as a header. A repeat of a delivery
// with the same body succeeds, and another body fails with ErrBodyConflict.
// A publish that JetStream does not acknowledge within five seconds fails.
func Store(bus natsjs.JetStream) intake.Store {
	return func(ctx context.Context, event envelope.Envelope) error {
		data, err := event.Encode()
		if err != nil {
			return fmt.Errorf("encode event: %w", err)
		}

		if len(data) > maxMsgSize {
			return intake.ErrStoreLimit
		}

		hash := envelope.BodyHash(event.Payload)
		msg := &nats.Msg{Subject: event.Subject(), Data: data, Header: nats.Header{}}
		msg.Header.Set(envelope.BodyHashHeader, hash)

		ctx, cancel := context.WithTimeout(ctx, publishTimeout)
		defer cancel()

		ack, err := bus.PublishMsg(ctx, msg, natsjs.WithMsgID(event.DeliveryKey()))
		if err != nil {
			return fmt.Errorf("publish event: %w", err)
		}

		if !ack.Duplicate {
			return nil
		}

		stream, err := bus.Stream(ctx, ack.Stream)
		if err != nil {
			return fmt.Errorf("open stream %s: %w", ack.Stream, err)
		}

		stored, err := stream.GetMsg(ctx, ack.Sequence)
		if err != nil {
			return fmt.Errorf("read the first copy of %s: %w", event.DeliveryKey(), err)
		}

		if stored.Header.Get(envelope.BodyHashHeader) != hash {
			return fmt.Errorf("%w: %s", intake.ErrBodyConflict, event.DeliveryKey())
		}

		return nil
	}
}

const (
	// tailIdle is how long a tail that does not follow waits for a message
	// before it decides the stream has nothing more to print.
	tailIdle = 2 * time.Second
	// tailStream is the stream that tail reads.
	tailStream = "EVENTS"
)

// Source says where and as whom to read.
type Source struct {
	// URL is the NATS server.
	URL string
	// Creds is the credentials file of the reader user, or empty for none.
	Creds string
}

// Query selects the events to tail.
type Query struct {
	// Provider and Event filter the subject. Empty matches any.
	Provider, Event string
	// Sequence starts the tail at that sequence when it is not zero.
	Sequence uint64
	// Time starts the tail at the first event stored at or after it when it
	// is not zero and Sequence is zero. With neither the tail starts at the
	// oldest event.
	Time time.Time
	// Follow keeps waiting for new events. Otherwise the tail ends after the
	// last event stored.
	Follow bool
}

// Entry is the stored headers of one event. The body is not read.
type Entry struct {
	Sequence uint64
	Subject  string
	Stored   time.Time
	// Delivery is the message ID, the delivery key of the event.
	Delivery string
	// BodyHash is the body hash header.
	BodyHash string
}

// Tail reads the EVENTS stream through an ordered consumer that only fetches
// headers, and calls emit for each event matching the query until the stream
// ends, ctx is canceled, or emit fails.
func Tail(ctx context.Context, source Source, query Query, emit func(Entry) error) error {
	filter, err := envelope.Filter(query.Provider, query.Event)
	if err != nil {
		return fmt.Errorf("build subject filter: %w", err)
	}

	options := []nats.Option{}
	if source.Creds != "" {
		options = append(options, nats.UserCredentials(source.Creds))
	}

	conn, err := nats.Connect(source.URL, options...)
	if err != nil {
		return fmt.Errorf("connect to NATS: %w", err)
	}

	defer conn.Close()

	bus, err := natsjs.New(conn)
	if err != nil {
		return fmt.Errorf("open JetStream: %w", err)
	}

	config := natsjs.OrderedConsumerConfig{
		FilterSubjects: []string{filter}, HeadersOnly: true, DeliverPolicy: natsjs.DeliverAllPolicy,
	}

	switch {
	case query.Sequence != 0:
		config.DeliverPolicy, config.OptStartSeq = natsjs.DeliverByStartSequencePolicy, query.Sequence
	case !query.Time.IsZero():
		config.DeliverPolicy, config.OptStartTime = natsjs.DeliverByStartTimePolicy, &query.Time
	}

	consumer, err := bus.OrderedConsumer(ctx, tailStream, config)
	if err != nil {
		return fmt.Errorf("open ordered consumer: %w", err)
	}

	messages, err := consumer.Messages()
	if err != nil {
		return fmt.Errorf("read messages: %w", err)
	}

	defer messages.Stop()

	stopOnCancel := context.AfterFunc(ctx, messages.Stop)
	defer stopOnCancel()

	return drain(ctx, messages, query.Follow, emit)
}

// drain emits each message of the iterator. Without follow it stops at the
// last event stored, or when no message arrives for tailIdle.
func drain(ctx context.Context, messages natsjs.MessagesContext, follow bool, emit func(Entry) error) error {
	var idle *time.Timer

	if !follow {
		idle = time.AfterFunc(tailIdle, messages.Stop)
		defer idle.Stop()
	}

	for {
		msg, err := messages.Next()
		if err != nil {
			if errors.Is(err, natsjs.ErrMsgIteratorClosed) && ctx.Err() == nil {
				return nil
			}

			return fmt.Errorf("read next event: %w", err)
		}

		meta, err := msg.Metadata()
		if err != nil {
			return fmt.Errorf("read event metadata: %w", err)
		}

		err = emit(Entry{
			Sequence: meta.Sequence.Stream, Subject: msg.Subject(), Stored: meta.Timestamp,
			Delivery: msg.Headers().Get(natsjs.MsgIDHeader), BodyHash: msg.Headers().Get(envelope.BodyHashHeader),
		})
		if err != nil {
			return err
		}

		if !follow {
			if meta.NumPending == 0 {
				return nil
			}

			idle.Reset(tailIdle)
		}
	}
}
