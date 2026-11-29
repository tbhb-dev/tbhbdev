// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/source/claude"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/spool"
)

const maxStatusline = 1 << 20

func statusline(ctx context.Context, args []string, input io.Reader, logger *slog.Logger) int {
	err := capture(args, input, time.Now())
	if err != nil {
		message := "statusline capture failed"
		if errors.Is(err, spool.ErrDirectory) {
			message = spool.ErrDirectory.Error()
		}

		logger.ErrorContext(ctx, message, "class", capacity.ErrorClass(err))
	}

	return 0
}

func capture(args []string, input io.Reader, now time.Time) error {
	flags := flag.NewFlagSet("statusline", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	dir := flags.String("spool-dir", os.Getenv("AGENT_CAPACITY_SPOOL_DIR"), "snapshot directory")
	vendor := flags.String("vendor", "", "snapshot vendor")

	_ = flags.String("account", "", "deprecated: account is resolved from Claude config")
	// Antigravity usage comes from the probe command, not from a status line.
	if flags.Parse(args) != nil || flags.NArg() != 0 || *vendor != "claude" {
		return capacity.ErrInvalidReading
	}

	if *dir == "" {
		return spool.ErrDirectory
	}

	data, err := io.ReadAll(io.LimitReader(input, maxStatusline+1))
	if err != nil {
		return fmt.Errorf("read statusline: %w", err)
	}

	if len(data) > maxStatusline {
		return capacity.ErrInvalidReading
	}

	var payload map[string]json.RawMessage
	if json.Unmarshal(data, &payload) != nil {
		return capacity.ErrInvalidReading
	}

	subtree, present := payload["rate_limits"]
	if !present {
		return nil
	}

	err = spool.Write(
		*dir,
		spool.Snapshot{Vendor: *vendor, Account: claude.ResolveAccount(), ObservedAt: now, Data: subtree},
	)
	if err != nil {
		return fmt.Errorf("write snapshot: %w", err)
	}

	return nil
}
