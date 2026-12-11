// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package derive splits a stored batch into one derived event per item. The
// caller acknowledges the batch's message only after Publish returns nil.
package derive

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"strconv"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
)

// ErrBody means the batch's body is not the JSON object its source sends.
var ErrBody = errors.New("batch body is not a JSON object with a list of items")

const derivedProvider = "derived"

// Parent is the stored message that holds a batch.
type Parent struct {
	Provider    string
	Name        string
	Delivery    string
	Traceparent string
	Payload     []byte
	Seq         uint64
}

// Message is one derived event, ready to publish.
type Message struct {
	Header  map[string]string
	Subject string
	// ID is the message ID that makes a repeated publish a duplicate.
	ID   string
	Body []byte
}

// Publisher stores a message and returns nil once JetStream acknowledged it.
type Publisher func(ctx context.Context, msg Message) error

// kind says which field of a batch holds its items, and which field of an
// item is its stable key.
type kind struct {
	name, items, key string
}

// kindOf names the kind of a batch, and reports whether it is one.
func kindOf(provider, name string) (kind, bool) {
	if provider == "grafana" && name == "alert" {
		return kind{name: "grafana_alert", items: "alerts", key: "fingerprint"}, true
	}

	return kind{name: "", items: "", key: ""}, false
}

// Split returns one message per item of the batch, in order. A message that
// is itself derived, or that is not a known batch, yields none.
func Split(parent Parent) ([]Message, error) {
	rule, known := kindOf(parent.Provider, parent.Name)
	if !known {
		return []Message{}, nil
	}

	var shared map[string]json.RawMessage

	err := json.Unmarshal(parent.Payload, &shared)
	if err != nil {
		return []Message{}, fmt.Errorf("%w: %w", ErrBody, err)
	}

	var items []json.RawMessage

	if raw, ok := shared[rule.items]; ok {
		err = json.Unmarshal(raw, &items)
		if err != nil {
			return []Message{}, fmt.Errorf("%w: %w", ErrBody, err)
		}
	}

	delete(shared, rule.items)

	origin, err := json.Marshal(map[string]any{
		"provider": parent.Provider, "delivery": parent.Delivery, "seq": parent.Seq,
	})
	if err != nil {
		return []Message{}, fmt.Errorf("encode parent: %w", err)
	}

	shared["parent"] = origin

	msgs := make([]Message, 0, len(items))

	for index, item := range items {
		shared["item"] = item

		msg, encodeErr := message(parent, rule, shared, key(item, rule.key, index))
		if encodeErr != nil {
			return []Message{}, encodeErr
		}

		msgs = append(msgs, msg)
	}

	return msgs, nil
}

// Publish publishes every derived message of the batch and returns nil only
// when each one was acknowledged. The first failure stops it, and the caller
// then leaves the batch unacknowledged: a repeat publishes only duplicates.
func Publish(ctx context.Context, parent Parent, publish Publisher) error {
	msgs, err := Split(parent)
	if err != nil {
		return err
	}

	for _, msg := range msgs {
		err = publish(ctx, msg)
		if err != nil {
			return fmt.Errorf("publish %s: %w", msg.ID, err)
		}
	}

	return nil
}

func message(parent Parent, rule kind, shared map[string]json.RawMessage, itemKey string) (Message, error) {
	body, err := json.Marshal(shared)
	if err != nil {
		return Message{}, fmt.Errorf("encode derived body: %w", err)
	}

	header := map[string]string{
		"Event-Provider": derivedProvider, "Event-Name": rule.name,
		"Event-Delivery":   parent.Delivery + "." + itemKey,
		"Event-Parent-Seq": strconv.FormatUint(parent.Seq, 10), "Event-Parent-Provider": parent.Provider,
		envelope.BodyHashHeader: envelope.BodyHash(body),
	}
	if parent.Traceparent != "" {
		header["traceparent"] = parent.Traceparent
	}

	return Message{
		Subject: "events." + derivedProvider + "." + rule.name,
		ID:      derivedProvider + ":" + parent.Provider + ":" + parent.Delivery + ":" + itemKey,
		Header:  header, Body: body,
	}, nil
}

// key is the item's own key, or its index when it has none.
func key(item json.RawMessage, field string, index int) string {
	var fields map[string]json.RawMessage

	var value string

	if json.Unmarshal(item, &fields) != nil || json.Unmarshal(fields[field], &value) != nil || value == "" {
		return strconv.Itoa(index)
	}

	return value
}
