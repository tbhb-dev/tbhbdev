// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package jetstream consumes EVENTS and reads and writes PARKED records.
package jetstream

import (
	"cmp"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/nats-io/nats.go"
	"go.tbhb.dev/tbhbdev/factory/events/envelope"

	natsjs "github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/derive"
	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/route"
)

var errSubject = errors.New("parked subject is not parked.<consumer>.<seq>.<rule>")

const (
	stream = "PARKED"
	// subjectParts is the token count of parked.<consumer>.<seq>.<rule>.
	subjectParts = 4

	publishTimeout = 5 * time.Second
	consumeTimeout = 10 * time.Second
)

type parks struct {
	bus    natsjs.JetStream
	stream natsjs.Stream
	name   string
}

func (p parks) Parked(ctx context.Context, seq uint64, rule string) (bool, error) {
	_, err := p.stream.GetLastMsgForSubject(ctx, fmt.Sprintf("parked.%s.%d.%s", p.name, seq, rule))
	if err != nil && !errors.Is(err, natsjs.ErrMsgNotFound) {
		return false, fmt.Errorf("read park record: %w", err)
	}

	return err == nil, nil
}

func (p parks) Park(ctx context.Context, seq uint64, rule, reason string) error {
	data, err := json.Marshal(map[string]string{"error": reason})
	if err != nil {
		return fmt.Errorf("encode park record: %w", err)
	}

	subject := fmt.Sprintf("parked.%s.%d.%s", p.name, seq, rule)

	_, err = p.bus.Publish(ctx, subject, data, natsjs.WithExpectStream(stream))
	if err != nil {
		return fmt.Errorf("write park record: %w", err)
	}

	return nil
}

// Start consumes GitHub deliveries and returns a function that drains the consumer.
func Start(ctx context.Context, url, creds, durable string, dispatcher route.Dispatcher) (_ func(), err error) {
	opts := []nats.Option{nats.MaxReconnects(-1)}
	if creds != "" {
		opts = append(opts, nats.UserCredentials(creds))
	}

	conn, err := nats.Connect(url, opts...)
	if err != nil {
		return nil, fmt.Errorf("connect to NATS: %w", err)
	}

	defer func() {
		if err != nil {
			conn.Close()
		}
	}()

	bus, err := natsjs.New(conn)
	if err != nil {
		return nil, fmt.Errorf("open JetStream: %w", err)
	}

	parked, err := bus.Stream(ctx, stream)
	if err != nil {
		return nil, fmt.Errorf("open park stream: %w", err)
	}

	var config natsjs.ConsumerConfig

	config.Durable, config.FilterSubject = durable, "events.github.>"
	config.AckPolicy, config.MaxAckPending = natsjs.AckExplicitPolicy, 1

	consumer, err := bus.CreateOrUpdateConsumer(ctx, "EVENTS", config)
	if err != nil {
		return nil, fmt.Errorf("configure GitHub consumer: %w", err)
	}

	dispatcher.Parks = parks{bus: bus, stream: parked, name: durable}
	handle := func(msg natsjs.Msg) { dispatch(ctx, &dispatcher, msg) }
	onError := func(_ natsjs.ConsumeContext, err error) {
		dispatcher.Log.ErrorContext(ctx, "consume EVENTS", "error", err)
	}

	consumption, err := consumer.Consume(handle, natsjs.PullMaxMessages(1), natsjs.ConsumeErrHandler(onError))
	if err != nil {
		return nil, fmt.Errorf("consume GitHub deliveries: %w", err)
	}

	return func() {
		consumption.Stop()
		<-consumption.Closed()
		conn.Close()
	}, nil
}

func dispatch(ctx context.Context, dispatcher *route.Dispatcher, msg natsjs.Msg) {
	ctx, cancel := context.WithTimeout(ctx, consumeTimeout)
	defer cancel()

	meta, err := msg.Metadata()
	if err != nil {
		dispatcher.Log.ErrorContext(ctx, "read delivery metadata", "error", err)

		return
	}

	headers := msg.Headers()
	decision := dispatcher.Handle(ctx, route.Event{
		Provider: headers.Get(envelope.ProviderHeader), Name: headers.Get(envelope.NameHeader),
		Delivery: headers.Get(envelope.DeliveryHeader), ReceivedAt: headers.Get(envelope.ReceivedAtHeader),
		Payload: msg.Data(), Seq: meta.Sequence.Stream, Repository: "",
	}, int(min(meta.NumDelivered, math.MaxInt)))

	if decision.Ack {
		err = msg.DoubleAck(ctx)
	} else {
		err = msg.NakWithDelay(decision.Delay)
	}

	if err != nil {
		dispatcher.Log.WarnContext(ctx, "respond to delivery", "seq", meta.Sequence.Stream, "error", err)
	}
}

// Publisher returns the derive port that publishes each message with its ID
// as the message ID. It returns nil once JetStream acknowledged the message,
// including a duplicate, and an error if no acknowledgment arrives within
// five seconds.
func Publisher(bus natsjs.JetStream) derive.Publisher {
	return func(ctx context.Context, msg derive.Message) error {
		out := &nats.Msg{Subject: msg.Subject, Data: msg.Body, Header: nats.Header{}}
		for name, value := range msg.Header {
			out.Header.Set(name, value)
		}

		ctx, cancel := context.WithTimeout(ctx, publishTimeout)
		defer cancel()

		_, err := bus.PublishMsg(ctx, out, natsjs.WithMsgID(msg.ID))
		if err != nil {
			return fmt.Errorf("publish derived event: %w", err)
		}

		return nil
	}
}

// List connects to NATS with the credentials file and returns the park
// records of the dispatcher consumer, for one rule or for every rule when the
// name is empty, in sequence order.
func List(ctx context.Context, url, creds, rule string) ([]route.ParkRecord, error) {
	conn, err := nats.Connect(url, nats.UserCredentials(creds))
	if err != nil {
		return nil, fmt.Errorf("connect to NATS: %w", err)
	}

	defer conn.Close()

	bus, err := natsjs.New(conn)
	if err != nil {
		return nil, fmt.Errorf("open JetStream: %w", err)
	}

	return list(ctx, bus, rule)
}

// list reads the last message of each subject that the filter selects.
func list(ctx context.Context, bus natsjs.JetStream, rule string) ([]route.ParkRecord, error) {
	filter := "parked.dispatcher.*.*"
	if rule != "" {
		filter = "parked.dispatcher.*." + rule
	}

	parked, err := bus.Stream(ctx, stream)
	if err != nil {
		return nil, fmt.Errorf("open stream %s: %w", stream, err)
	}

	info, err := parked.Info(ctx, natsjs.WithSubjectFilter(filter))
	if err != nil {
		return nil, fmt.Errorf("list parked subjects: %w", err)
	}

	records := make([]route.ParkRecord, 0, len(info.State.Subjects))

	for subject := range info.State.Subjects {
		record, readErr := read(ctx, parked, subject)
		if readErr != nil {
			return nil, readErr
		}

		records = append(records, record)
	}

	slices.SortFunc(records, func(a, b route.ParkRecord) int {
		return cmp.Or(cmp.Compare(a.Seq, b.Seq), strings.Compare(a.Rule, b.Rule))
	})

	return records, nil
}

func read(ctx context.Context, parked natsjs.Stream, subject string) (route.ParkRecord, error) {
	parts := strings.Split(subject, ".")
	if len(parts) != subjectParts {
		return route.ParkRecord{}, fmt.Errorf("%w: %q", errSubject, subject)
	}

	seq, err := strconv.ParseUint(parts[2], 10, 64)
	if err != nil {
		return route.ParkRecord{}, fmt.Errorf("parked subject %q: %w", subject, err)
	}

	msg, err := parked.GetLastMsgForSubject(ctx, subject)
	if err != nil {
		return route.ParkRecord{}, fmt.Errorf("read park record %s: %w", subject, err)
	}

	var body struct {
		Error string `json:"error"`
	}

	err = json.Unmarshal(msg.Data, &body)
	if err != nil {
		return route.ParkRecord{}, fmt.Errorf("decode park record %s: %w", subject, err)
	}

	return route.ParkRecord{Seq: seq, Rule: parts[3], Error: body.Error}, nil
}
