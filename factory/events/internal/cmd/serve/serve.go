// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package serve is the serve leaf: it answers health until a signal drains it.
package serve

import (
	"context"
	"fmt"

	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/httpserver"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/intake"
)

// Run serves on listen until ctx is canceled.
func Run(ctx context.Context, listen, repositories string) error {
	// Validate the webhook policy before opening the health listener.
	_, err := intake.ParseRepositories(repositories)
	if err != nil {
		return fmt.Errorf("configure --repositories or TBHBDEV_EVENTS_REPOSITORIES: %w", err)
	}

	err = httpserver.Serve(ctx, listen)
	if err != nil {
		return fmt.Errorf("serve: %w", err)
	}

	return nil
}
