// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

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

const (
	fiveHour = 5 * time.Hour
	sevenDay = 7 * 24 * time.Hour
)

func statusline(ctx context.Context, args []string, input io.Reader, logger *slog.Logger) int {
	err := capture(args, input, time.Now(), logger)
	if err != nil {
		message := "statusline capture failed"
		if errors.Is(err, spool.ErrDirectory) {
			message = spool.ErrDirectory.Error()
		}

		logger.ErrorContext(ctx, message, "class", capacity.ErrorClass(err))
	}

	return 0
}

func capture(args []string, input io.Reader, now time.Time, logger *slog.Logger) error {
	flags := flag.NewFlagSet("statusline", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	flags.String(flagSpoolDir, "", "snapshot directory")
	vendor := flags.String("vendor", "", "snapshot vendor")

	source := sourceFlag(flags, "source", "", "capacity source alias", logger)
	kind := kindFlag(flags, "source-kind")
	// Antigravity usage comes from the probe command, not from a status line.
	if flags.Parse(args) != nil || flags.NArg() != 0 || *vendor != "claude" || !spool.ValidIdentity(*vendor, *source) ||
		!capacity.Kind(*kind).Valid() {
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

	snapshot, mergeErr := retainWindows(values.spoolDir, spool.Snapshot{
		Vendor: "claude", Account: *source, Kind: capacity.Kind(*kind), ObservedAt: now, Data: subtree,
	})

	err = errors.Join(mergeErr, spool.Write(values.spoolDir, snapshot))
	if err != nil {
		return fmt.Errorf("write snapshot: %w", err)
	}

	return nil
}

// retainWindows keeps each window the new capture lacks from the capacity source's
// previous snapshot, with its original observation time, until the window
// length has passed.
func retainWindows(dir string, snapshot spool.Snapshot) (spool.Snapshot, error) {
	current := decodeObject(snapshot.Data)

	old := previousOf(dir, snapshot)
	if current == nil || old == nil {
		return snapshot, nil
	}

	retained := keepWindows(*old, current, snapshot.ObservedAt)
	if len(retained) == 0 {
		return snapshot, nil
	}

	merged, err := json.Marshal(current)
	snapshot.WindowObservedAt = retained
	snapshot.Data = merged

	return snapshot, errors.Join(err)
}

// previousOf returns the capacity source's stored snapshot. An unreadable spool has
// none, so the new capture replaces it.
func previousOf(dir string, snapshot spool.Snapshot) *spool.Snapshot {
	previous, _, err := spool.Read(dir, "claude")
	if err != nil {
		return nil
	}

	for _, old := range previous {
		if old.Account == snapshot.Account && old.Kind.WithDefault() == snapshot.Kind {
			return &old
		}
	}

	return nil
}

// decodeObject returns the members of a JSON object, or nil for anything else.
func decodeObject(raw json.RawMessage) map[string]json.RawMessage {
	var members map[string]json.RawMessage
	if json.Unmarshal(raw, &members) != nil {
		return nil
	}

	return members
}

// keepWindows copies the windows that old holds and current lacks into current,
// returning when each was observed.
func keepWindows(old spool.Snapshot, current map[string]json.RawMessage, now time.Time) map[string]time.Time {
	retained := map[string]time.Time{}

	windows := decodeObject(old.Data)

	for _, window := range []struct {
		key    string
		length time.Duration
	}{{"five_hour", fiveHour}, {"seven_day", sevenDay}} {
		observed, ok := old.WindowObservedAt[window.key]
		if !ok {
			observed = old.ObservedAt
		}

		if live(current[window.key]) || !live(windows[window.key]) || now.Sub(observed) > window.length {
			continue
		}

		current[window.key] = windows[window.key]
		retained[window.key] = observed.UTC()
	}

	return retained
}

// live reports whether a window value holds a reading.
func live(value json.RawMessage) bool {
	return string(value) != "" && string(value) != "null"
}
