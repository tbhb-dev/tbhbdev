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
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/spool"
)

const maxStatusline = 1 << 20

// windowLengths lists the windows a partial capture keeps from the previous one.
var windowLengths = map[string]time.Duration{
	"five_hour": 5 * time.Hour,
	"seven_day": 7 * 24 * time.Hour,
}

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
	flags.String(flagSpoolDir, "", "snapshot directory")
	vendor := flags.String("vendor", "", "snapshot vendor")

	account := flags.String("account", "", "account alias")
	// Antigravity usage comes from the probe command, not from a status line.
	if flags.Parse(args) != nil || flags.NArg() != 0 || *vendor != "claude" || !spool.ValidIdentity(*vendor, *account) {
		return capacity.ErrInvalidReading
	}

	values, err := readSettings(os.LookupEnv, flags)
	if err != nil {
		return capacity.ErrInvalidReading
	}

	if values.spoolDir == "" {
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

	err = spool.Write(values.spoolDir, retainWindows(values.spoolDir, *account, now, subtree))
	if err != nil {
		return fmt.Errorf("write snapshot: %w", err)
	}

	return nil
}

// retainWindows keeps each window the new capture lacks from the account's
// previous snapshot, with its original observation time, until the window
// length has passed.
func retainWindows(dir, account string, now time.Time, subtree json.RawMessage) spool.Snapshot {
	snapshot := spool.Snapshot{Vendor: "claude", Account: account, ObservedAt: now, Data: subtree}

	var current map[string]json.RawMessage
	if json.Unmarshal(subtree, &current) != nil || current == nil {
		return snapshot
	}

	// An unreadable previous snapshot is replaced, as before.
	previous, _, _ := spool.Read(dir, "claude")
	for _, old := range previous {
		if old.Account != account {
			continue
		}

		var windows map[string]json.RawMessage
		if json.Unmarshal(old.Data, &windows) != nil {
			break
		}

		for key, length := range windowLengths {
			observed, ok := old.WindowObservedAt[key]
			if !ok {
				observed = old.ObservedAt
			}

			value, held := windows[key]
			if raw, supplied := current[key]; (supplied && string(raw) != "null") || !held || string(value) == "null" ||
				now.Sub(observed) > length {
				continue
			}

			current[key] = value

			if snapshot.WindowObservedAt == nil {
				snapshot.WindowObservedAt = map[string]time.Time{}
			}

			snapshot.WindowObservedAt[key] = observed.UTC()
		}
	}

	if len(snapshot.WindowObservedAt) == 0 {
		return snapshot
	}

	merged, err := json.Marshal(current)
	if err != nil {
		return snapshot
	}

	snapshot.Data = merged

	return snapshot
}
