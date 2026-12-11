// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package derive splits a stored batch into one derived event per item.
package derive

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"strconv"
)

const (
	grafana         = "grafana"
	grafanaAlert    = "alert"
	derivedProvider = "derived"
	derivedName     = "grafana_alert"
	subject         = "events.derived." + derivedName
)

// ErrMalformed means a notification can't be split: its body isn't a JSON
// object with an alerts array, or an alert has no fingerprint.
var ErrMalformed = errors.New("malformed notification")

// Parent is the stored message a derivation reads.
type Parent struct {
	Provider    string
	Name        string
	Delivery    string
	Traceparent string
	Body        []byte
	Seq         uint64
}

// Message is one derived event to publish. ID is the JetStream message ID,
// which makes a repeated publish a duplicate.
type Message struct {
	Header  map[string]string
	Subject string
	ID      string
	Body    []byte
}

// Publisher stores a message and returns once JetStream has acknowledged it.
type Publisher interface {
	Publish(ctx context.Context, msg Message) error
}

// Deriver publishes the derived events of a parent.
type Deriver struct {
	Publisher Publisher
}

// Derive publishes one message per alert of a Grafana notification and
// returns nil once JetStream has acknowledged every one, so the caller
// acknowledges the parent only after that. A repeat after a crash publishes
// the same message IDs, which JetStream drops. Any other message, and any
// derived one, derives nothing.
func (d Deriver) Derive(ctx context.Context, parent Parent) error {
	if parent.Provider != grafana || parent.Name != grafanaAlert {
		return nil
	}

	var batch map[string]json.RawMessage

	err := json.Unmarshal(parent.Body, &batch)
	if err != nil {
		return fmt.Errorf("%w: %w", ErrMalformed, err)
	}

	var alerts []json.RawMessage

	err = json.Unmarshal(batch["alerts"], &alerts)
	if err != nil {
		return fmt.Errorf("%w: alerts: %w", ErrMalformed, err)
	}

	delete(batch, "alerts")

	messages := make([]Message, 0, len(alerts))

	for _, alert := range alerts {
		msg, built := message(parent, batch, alert)
		if built != nil {
			return built
		}

		messages = append(messages, msg)
	}

	for _, msg := range messages {
		err = d.Publisher.Publish(ctx, msg)
		if err != nil {
			return fmt.Errorf("publish %s: %w", msg.ID, err)
		}
	}

	return nil
}

// message builds the derived event of one alert from the batch's shared
// fields and the alert's own bytes.
func message(parent Parent, shared map[string]json.RawMessage, alert json.RawMessage) (Message, error) {
	var key struct {
		Fingerprint string `json:"fingerprint"`
	}

	err := json.Unmarshal(alert, &key)
	if err != nil || key.Fingerprint == "" {
		return Message{}, fmt.Errorf("%w: alert without a fingerprint", ErrMalformed)
	}

	origin, err := json.Marshal(map[string]any{
		"provider": parent.Provider, "delivery": parent.Delivery, "seq": parent.Seq,
	})
	if err != nil {
		return Message{}, fmt.Errorf("encode parent: %w", err)
	}

	body := maps.Clone(shared)
	body["parent"], body["item"] = origin, alert

	// HTML escaping stays off so that the item's bytes reach the body as they came.
	var out bytes.Buffer

	encoder := json.NewEncoder(&out)
	encoder.SetEscapeHTML(false)

	err = encoder.Encode(body)
	if err != nil {
		return Message{}, fmt.Errorf("encode derived body: %w", err)
	}

	data := bytes.TrimSuffix(out.Bytes(), []byte("\n"))

	header := map[string]string{
		"Event-Provider": derivedProvider, "Event-Name": derivedName,
		"Event-Delivery":        parent.Delivery + "." + key.Fingerprint,
		"Event-Parent-Seq":      strconv.FormatUint(parent.Seq, 10),
		"Event-Parent-Provider": parent.Provider,
		"Event-Body-SHA256":     bodyHash(data),
	}
	if parent.Traceparent != "" {
		header["traceparent"] = parent.Traceparent
	}

	return Message{
		Subject: subject, Header: header, Body: data,
		ID: derivedProvider + ":" + parent.Provider + ":" + parent.Delivery + ":" + key.Fingerprint,
	}, nil
}

func bodyHash(body []byte) string {
	sum := sha256.Sum256(body)

	return hex.EncodeToString(sum[:])
}
