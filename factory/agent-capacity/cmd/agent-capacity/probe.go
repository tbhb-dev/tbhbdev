// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"io/fs"
	"log/slog"
	"os"
	"os/exec"
	"path/filepath"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/source/agy"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/source/claude"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/spool"
)

// The usage command waits up to 100 seconds for its own answer.
const (
	probeTimeout = 2 * time.Minute
	vendorClaude = "claude"
)

// usageWaitDelay bounds the wait for the output pipe after the deadline kills the command.
// A child process of the command could otherwise hold the pipe open past the deadline.
const usageWaitDelay = 5 * time.Second

// usageCommand builds the request to the Antigravity command on PATH for quota, which neither starts an agent turn
// nor spends quota. It inherits the environment. The caller picks the account through the home directory.
func usageCommand(ctx context.Context) *exec.Cmd {
	command := exec.CommandContext(
		ctx, "agy", "-p", "/usage", "--output-format", "json", "--print-timeout", "100s",
	)
	command.WaitDelay = usageWaitDelay

	return command
}

// runUsage asks the Antigravity command for quota.
func runUsage(ctx context.Context) ([]byte, error) {
	return runCommand(ctx, usageCommand(ctx))
}

// runCommand keeps at most one byte past the size limit of the output, which the caller rejects.
// Errors keep their cause for logging: a missing command counts as a missing file,
// and a command killed at the deadline or on cancel reports the context's error
// instead of the signal.
func runCommand(ctx context.Context, command *exec.Cmd) ([]byte, error) {
	output := &limitedBuffer{data: nil, limit: maxStatusline + 1}
	command.Stdout = output

	err := command.Run()

	switch {
	case err == nil:
	case ctx.Err() != nil:
		return nil, fmt.Errorf("run usage command: %w", ctx.Err())
	case errors.Is(err, exec.ErrNotFound):
		return nil, fmt.Errorf("run usage command: %w: %w", fs.ErrNotExist, err)
	default:
		return nil, fmt.Errorf("run usage command: %w", err)
	}

	return output.data, nil
}

// limitedBuffer keeps the first limit bytes written to it and drops the rest without an error.
type limitedBuffer struct {
	data  []byte
	limit int
}

func (b *limitedBuffer) Write(p []byte) (int, error) {
	keep := min(len(p), b.limit-len(b.data))
	b.data = append(b.data, p[:keep]...)

	return len(p), nil
}

type probeOptions struct {
	dir        string
	vendor     string
	eventsFile string
	account    string
	interval   time.Duration
}

func parseProbe(args []string) (probeOptions, error) {
	flags := flag.NewFlagSet("probe", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	flags.String(flagSpoolDir, "", "snapshot directory")
	vendor := flags.String("vendor", "agy", "probe vendor")
	eventsFile := flags.String("events-file", "", "Claude rate limit events file")
	account := flags.String("account", "", "account alias")
	interval := flags.Duration("interval", 0, "probe repeat interval")

	if flags.Parse(args) != nil || flags.NArg() != 0 || !spool.ValidIdentity(*vendor, *account) || *interval < 0 {
		return probeOptions{}, capacity.ErrInvalidReading
	}

	values, err := readSettings(os.LookupEnv, flags)
	if err != nil {
		return probeOptions{}, capacity.ErrInvalidReading
	}

	if *vendor != vendorClaude && values.spoolDir == "" {
		return probeOptions{}, spool.ErrDirectory
	}

	return probeOptions{
		dir:        values.spoolDir,
		vendor:     *vendor,
		eventsFile: *eventsFile,
		account:    *account,
		interval:   *interval,
	}, nil
}

func logProbeFailure(ctx context.Context, opts probeOptions, err error, logger *slog.Logger) {
	message := "probe failed"
	if errors.Is(err, spool.ErrDirectory) {
		message = spool.ErrDirectory.Error()
	}

	logger.ErrorContext(
		ctx,
		message,
		"account", opts.account,
		"vendor", opts.vendor,
		"class", capacity.ErrorClass(err),
	)
}

func realTimer(d time.Duration) (<-chan time.Time, func()) {
	timer := time.NewTimer(d)

	return timer.C, func() { timer.Stop() }
}

func earliestReset(readings []capacity.Reading, now time.Time) (time.Time, bool) {
	var earliest time.Time

	for _, reading := range readings {
		if !reading.ResetAt.After(now) {
			continue
		}

		if earliest.IsZero() || reading.ResetAt.Before(earliest) {
			earliest = reading.ResetAt
		}
	}

	return earliest, !earliest.IsZero()
}

func crossedReset(nextReset, started, current time.Time) bool {
	return !nextReset.IsZero() && started.Before(nextReset) && !nextReset.After(current)
}

func (r Runtime) runProbeLoop(
	ctx context.Context,
	opts probeOptions,
	logger *slog.Logger,
	now func() time.Time,
	newTimer func(time.Duration) (<-chan time.Time, func()),
) {
	var nextReset time.Time

	for {
		started := now()
		readings, err := r.probeOnce(ctx, opts, started, logger)
		current := now()

		if err != nil {
			logProbeFailure(ctx, opts, err, logger)
		} else if reset, ok := earliestReset(readings, current); ok {
			nextReset = reset
		}

		if ctx.Err() != nil {
			return
		}

		if err != nil && crossedReset(nextReset, started, current) {
			nextReset = time.Time{}

			continue
		}

		if !nextReset.After(current) {
			nextReset = time.Time{}
		}

		intervalCh, stopInterval := newTimer(opts.interval)

		var resetCh <-chan time.Time

		stopReset := func() {}
		if !nextReset.IsZero() {
			resetCh, stopReset = newTimer(nextReset.Sub(current))
		}

		select {
		case <-ctx.Done():
			stopInterval()
			stopReset()

			return
		case <-intervalCh:
			stopReset()
		case <-resetCh:
			stopInterval()
		}
	}
}

func (r Runtime) probe(ctx context.Context, args []string, logger *slog.Logger) int {
	opts, err := parseProbe(args)
	if err != nil {
		logProbeFailure(ctx, opts, err, logger)

		return 1
	}

	if opts.interval > 0 {
		r.runProbeLoop(ctx, opts, logger, time.Now, realTimer)

		return 0
	}

	_, err = r.probeOnce(ctx, opts, time.Now(), logger)
	if err == nil {
		return 0
	}

	logProbeFailure(ctx, opts, err, logger)

	return 1
}

// probeUsage captures the selected vendor's usage for one account.
func (r Runtime) probeUsage(ctx context.Context, args []string, now time.Time, logger *slog.Logger) error {
	opts, err := parseProbe(args)
	if err != nil {
		return err
	}

	_, err = r.probeOnce(ctx, opts, now, logger)

	return err
}

func (r Runtime) probeOnce(
	ctx context.Context, opts probeOptions, now time.Time, logger *slog.Logger,
) ([]capacity.Reading, error) {
	switch opts.vendor {
	case vendorClaude:
		return r.probeClaude(ctx, opts.eventsFile, opts.account, now)
	case "codex":
		return probeCodex(ctx, opts.dir, opts.account, now, logger)
	default:
		return r.probeAgy(ctx, opts.dir, opts.account, now)
	}
}

func (r Runtime) probeAgy(ctx context.Context, dir, account string, now time.Time) ([]capacity.Reading, error) {
	if r.Usage == nil {
		return nil, capacity.ErrInvalidReading
	}

	ctx, cancel := context.WithTimeout(ctx, probeTimeout)
	defer cancel()

	output, err := r.Usage(ctx)
	if err != nil {
		return nil, err
	}

	var payload struct {
		Status  string `json:"status"`
		Command struct {
			Name string          `json:"name"`
			Data json.RawMessage `json:"data"`
		} `json:"command"`
	}
	if len(output) > maxStatusline || json.Unmarshal(output, &payload) != nil ||
		payload.Status != "SUCCESS" || payload.Command.Name != "usage" {
		return nil, capacity.ErrInvalidReading
	}

	snapshot := spool.Snapshot{Vendor: "agy", Account: account, ObservedAt: now, Data: payload.Command.Data}

	readings, err := agy.Parse(snapshot)
	if err != nil {
		return nil, fmt.Errorf("check usage data: %w", err)
	}

	err = spool.Write(dir, snapshot)
	if err != nil {
		return nil, fmt.Errorf("write snapshot: %w", err)
	}

	return readings, nil
}

func runClaudeUsage(ctx context.Context) ([]byte, error) {
	command := exec.CommandContext(
		ctx, "claude", "-p", "Reply with the single word ok.", "--model", "haiku", "--max-turns", "1",
		"--output-format", "stream-json", "--verbose",
	)
	command.WaitDelay = usageWaitDelay

	return runCommand(ctx, command)
}

func (r Runtime) probeClaude(
	ctx context.Context, path, account string, now time.Time,
) ([]capacity.Reading, error) {
	if path == "" || r.ClaudeUsage == nil {
		return nil, capacity.ErrInvalidReading
	}

	ctx, cancel := context.WithTimeout(ctx, probeTimeout)
	defer cancel()

	output, err := r.ClaudeUsage(ctx)
	if err != nil {
		return nil, err
	}

	if len(output) > maxStatusline {
		return nil, capacity.ErrInvalidReading
	}

	var events []byte

	for line := range bytes.SplitSeq(output, []byte("\n")) {
		var event map[string]json.RawMessage
		if json.Unmarshal(line, &event) != nil {
			continue
		}

		var kind string
		if json.Unmarshal(event["type"], &kind) == nil && kind == "rate_limit_event" {
			events = append(events, line...)
			events = append(events, '\n')
		}
	}

	if len(events) == 0 {
		return nil, capacity.ErrInvalidReading
	}

	err = writeClaudeEvents(path, events, os.CreateTemp)
	if err != nil {
		return nil, err
	}

	registry, err := claude.RegisterTranscripts(path, account)
	if err != nil {
		return nil, fmt.Errorf("register transcripts: %w", err)
	}

	readings, _ := registry.Read(ctx, now)

	return readings, nil
}

func writeClaudeEvents(path string, events []byte, create func(string, string) (*os.File, error)) error {
	file, err := create(filepath.Dir(path), ".events-*")
	if err != nil {
		return fmt.Errorf("create events file: %w", err)
	}
	defer os.Remove(file.Name())

	_, writeErr := file.Write(events)

	err = errors.Join(writeErr, file.Close())
	if err != nil {
		return err
	}

	return errors.Join(os.Rename(file.Name(), path))
}
