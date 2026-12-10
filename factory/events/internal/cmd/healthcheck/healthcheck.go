// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package healthcheck is the healthcheck leaf: it probes a running serve leaf.
package healthcheck

import (
	"context"
	"fmt"

	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/httpserver"
)

// Run fails unless the service on listen answers /healthz.
func Run(ctx context.Context, listen string) error {
	err := httpserver.Probe(ctx, listen)
	if err != nil {
		return fmt.Errorf("healthcheck: %w", err)
	}

	return nil
}
