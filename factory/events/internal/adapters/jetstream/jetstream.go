// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package jetstream stores each event once in the EVENTS stream of JetStream.
package jetstream

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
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
	parkedMsgSize  = 1 << 20
	// The server charges each cap once per replica against the account limit
	// of 28 GiB: 3 * (8 + 1 GiB) + 3 * 256 MiB is 27.75 GiB.
	eventsBytes = 8 << 30
	parkedBytes = 1 << 30
	stateBytes  = 256 << 20
)

// mask is what a Secret prints in place of its value.
const mask = "[redacted]"

// Secret is a credential value that every formatting path masks.
type Secret string

// String returns the mask.
func (Secret) String() string { return mask }

// GoString returns the mask.
func (Secret) GoString() string { return mask }

// LogValue returns the mask for log/slog.
func (Secret) LogValue() slog.Value { return slog.StringValue(mask) }

// MarshalText returns the mask.
func (Secret) MarshalText() ([]byte, error) { return []byte(mask), nil }

// Credentials is the user JWT and the NKey seed that sign the server's nonce.
// The caller resolves both from their references, and they stay in memory.
type Credentials struct {
	JWT  Secret
	Seed Secret
}

// Connect connects to the server as the user that the credentials name and
// keeps state ready while the connection is up.
func Connect(url string, creds Credentials, state *health.State) (*nats.Conn, error) {
	conn, err := nats.Connect(url,
		nats.UserJWTAndSeed(string(creds.JWT), string(creds.Seed)),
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
			Name: "EVENTS", Subjects: []string{"events.>"}, MaxBytes: eventsBytes, MaxMsgSize: envelope.MaxMessage,
			Duplicates: dedupeWindow, AllowDirect: true, DenyDelete: true, DenyPurge: true,
		},
		{Name: "PARKED", Subjects: []string{"parked.>"}, MaxBytes: parkedBytes, MaxMsgSize: parkedMsgSize},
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

// Store returns the intake store that publishes each request body unchanged
// on the event's subject, with the delivery metadata and the body hash in
// headers and the delivery key as the message ID. A repeat of a delivery with
// the same body succeeds, and another body fails with ErrBodyConflict. A
// publish that JetStream does not acknowledge within five seconds fails.
func Store(bus natsjs.JetStream) intake.Store {
	return func(ctx context.Context, event envelope.Envelope) error {
		if len(event.Payload) > envelope.MaxBody {
			return intake.ErrStoreLimit
		}

		msg := &nats.Msg{Subject: event.Subject(), Data: event.Payload, Header: nats.Header{}}
		for name, value := range event.Headers() {
			msg.Header.Set(name, value)
		}

		hash := msg.Header.Get(envelope.BodyHashHeader)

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

// Message is a stored event as the stream holds it.
type Message struct {
	Header   map[string]string
	Subject  string
	Body     []byte
	Sequence uint64
}

// Newest returns the newest message of the EVENTS stream on subject, and false when the subject has none.
func Newest(ctx context.Context, bus natsjs.JetStream, subject string) (Message, bool, error) {
	var none Message

	stream, err := bus.Stream(ctx, "EVENTS")
	if err != nil {
		return none, false, fmt.Errorf("open stream EVENTS: %w", err)
	}

	raw, err := stream.GetLastMsgForSubject(ctx, subject)
	if errors.Is(err, natsjs.ErrMsgNotFound) {
		return none, false, nil
	}

	if err != nil {
		return none, false, fmt.Errorf("read the newest message of %s: %w", subject, err)
	}

	header := make(map[string]string, len(raw.Header))
	for name := range raw.Header {
		header[name] = raw.Header.Get(name)
	}

	return Message{Header: header, Subject: raw.Subject, Body: raw.Data, Sequence: raw.Sequence}, true, nil
}
