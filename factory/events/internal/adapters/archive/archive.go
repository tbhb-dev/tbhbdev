// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package archive copies JetStream deliveries to the gateway's Postgres database.
package archive

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/lib/pq"

	natsjs "github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
)

const retryDelay = 5 * time.Second

var errDatabase = errors.New(
	"TBHBDEV_EVENTS_DATABASE_URL_FILE must contain a Postgres connection for gateway_app on gateway",
)

// Start consumes EVENTS and acknowledges a delivery after its row is durable.
func Start(ctx context.Context, bus natsjs.JetStream, path string, logger *slog.Logger) (func(), error) {
	data, err := os.ReadFile(filepath.Clean(path))
	if err != nil {
		return nil, fmt.Errorf("read TBHBDEV_EVENTS_DATABASE_URL_FILE: %w", err)
	}

	config, err := pq.NewConfig(strings.TrimSpace(string(data)))
	if err != nil || config.User != "gateway_app" || config.Database != "gateway" {
		return nil, errDatabase
	}

	config.ConnectTimeout = retryDelay

	connector, err := pq.NewConnectorConfig(config)
	if err != nil {
		return nil, errDatabase
	}

	settings := new(natsjs.ConsumerConfig)
	settings.Durable = "archive"
	settings.AckPolicy = natsjs.AckExplicitPolicy
	settings.MaxAckPending = 1

	durable, err := bus.CreateOrUpdateConsumer(ctx, "EVENTS", *settings)
	if err != nil {
		return nil, fmt.Errorf("configure archive consumer: %w", err)
	}

	pool := sql.OpenDB(connector)

	consumer, err := durable.Consume(func(msg natsjs.Msg) {
		writeCtx, cancel := context.WithTimeout(ctx, retryDelay)
		defer cancel()

		headers := msg.Headers()
		_, writeErr := pool.ExecContext(writeCtx, `
			INSERT INTO public.events (provider, delivery_id, event_name, received_at, payload)
			VALUES ($1, $2, $3, $4, $5)
			ON CONFLICT (provider, delivery_id) DO NOTHING
		`, headers.Get(envelope.ProviderHeader), headers.Get(envelope.DeliveryHeader),
			headers.Get(envelope.NameHeader), headers.Get(envelope.ReceivedAtHeader), msg.Data())

		var ackErr error

		if writeErr != nil {
			logger.ErrorContext(ctx, "write event archive", "error", writeErr)

			ackErr = msg.NakWithDelay(retryDelay)
		} else {
			ackErr = msg.Ack()
		}

		if ackErr != nil {
			logger.ErrorContext(ctx, "respond to archive delivery", "error", ackErr)
		}
	}, natsjs.PullMaxMessages(1), natsjs.ConsumeErrHandler(func(_ natsjs.ConsumeContext, err error) {
		logger.ErrorContext(ctx, "consume archive deliveries", "error", err)
	}))
	if err != nil {
		_ = pool.Close()

		return nil, fmt.Errorf("start archive consumer: %w", err)
	}

	return func() {
		consumer.Stop()
		<-consumer.Closed()

		_ = pool.Close()
	}, nil
}
