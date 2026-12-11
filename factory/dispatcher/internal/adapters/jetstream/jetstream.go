// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package jetstream publishes the dispatcher's derived events on the EVENTS
// stream of JetStream.
package jetstream

import (
	"context"
	"fmt"
	"time"

	"github.com/nats-io/nats.go"

	natsjs "github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/domain/derive"
)

const publishTimeout = 5 * time.Second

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
