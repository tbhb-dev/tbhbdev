// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package serve runs the gateway's HTTP listener and archive consumer.
package serve

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/support/repofilter"

	natsjs "github.com/nats-io/nats.go/jetstream"

	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/archive"
	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/httpin"
	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/httpserver"
	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/jetstream"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/health"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/intake"
)

var errWebhookSecret = errors.New("TBHBDEV_EVENTS_GITHUB_SECRET is required with TBHBDEV_EVENTS_NATS_URL")

// Run serves on listen until ctx is canceled.
func Run(ctx context.Context, listen, repositories string, getenv func(string) string, logger *slog.Logger) error {
	var (
		filter repofilter.Filter
		err    error
	)

	if repositories != "" {
		filter, err = repofilter.Parse(repositories)
		if err != nil {
			return fmt.Errorf("configure --repositories or TBHBDEV_EVENTS_REPOSITORIES: %w", err)
		}
	}

	state := new(health.State)
	state.SetReady(true)

	webhook := http.NotFoundHandler()

	if natsURL := getenv("TBHBDEV_EVENTS_NATS_URL"); natsURL != "" {
		secret := getenv("TBHBDEV_EVENTS_GITHUB_SECRET")
		if strings.TrimSpace(secret) == "" {
			return errWebhookSecret
		}

		conn, connectErr := jetstream.Connect(natsURL, jetstream.Credentials{
			JWT:  jetstream.Secret(getenv("TBHBDEV_EVENTS_NATS_JWT")),
			Seed: jetstream.Secret(getenv("TBHBDEV_EVENTS_NATS_SEED")),
		}, state)
		if connectErr != nil {
			return fmt.Errorf("start gateway: %w", connectErr)
		}
		defer conn.Close()

		bus, busErr := natsjs.New(conn)
		if busErr != nil {
			return fmt.Errorf("open JetStream: %w", busErr)
		}

		stop, archiveErr := archive.Start(ctx, bus, getenv("TBHBDEV_EVENTS_DATABASE_URL_FILE"), logger)
		if archiveErr != nil {
			return fmt.Errorf("start gateway: %w", archiveErr)
		}
		defer stop()

		webhook = httpin.Public(
			intake.GitHub{Store: jetstream.Store(bus), Logger: logger, Repositories: filter},
			[]byte(secret),
		)
	}

	err = httpserver.Serve(ctx, listen, state, webhook)
	if err != nil {
		return fmt.Errorf("serve: %w", err)
	}

	return nil
}
