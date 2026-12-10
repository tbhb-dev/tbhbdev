// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package codex

import (
	"context"
	"fmt"
	"log/slog"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/spool"
)

// Capture validates the rate limits before replacing the quota snapshot.
func Capture(
	ctx context.Context, env []string, dir, account string, now time.Time, logger *slog.Logger,
) ([]capacity.Reading, error) {
	data, err := readRateLimits(ctx, env)
	if err != nil {
		return nil, err
	}

	snapshot := spool.Snapshot{Vendor: "codex", Account: account, ObservedAt: now, Data: data}

	readings, err := Parse(ctx, logger, snapshot, now)
	if err != nil {
		return nil, fmt.Errorf("check Codex data: %w", err)
	}

	err = spool.Write(dir, snapshot)
	if err != nil {
		return nil, fmt.Errorf("write snapshot: %w", err)
	}

	return readings, nil
}
