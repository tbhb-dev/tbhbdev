// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"sync"
)

const (
	gatewayLogName     = "gateway.log"
	gatewayLogLimit    = 1 << 20
	gatewayLogBackup   = ".1"
	gatewayLogDirMode  = 0o700
	gatewayLogFileMode = 0o600

	gatewayDelivered = "delivered"
	gatewayDuplicate = "duplicate"
	gatewayFailed    = "failed"
)

// gatewayOutcomes counts what became of each gateway event.
type gatewayOutcomes struct {
	Delivered int `json:"delivered"`
	Duplicate int `json:"duplicate"`
	Failed    int `json:"failed"`
}

// rotatingLog keeps the log file within gatewayLogLimit and one backup.
type rotatingLog struct {
	file *os.File
	path string
	size int64
	mu   sync.Mutex
}

func openRotatingLog(path string) (*rotatingLog, error) {
	log := &rotatingLog{file: nil, path: path, size: 0, mu: sync.Mutex{}}

	return log, log.reopen()
}

func (l *rotatingLog) Write(data []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()

	rotated := true

	pathInfo, pathErr := os.Stat(l.path)
	if pathErr == nil {
		info, statErr := l.file.Stat()
		if statErr != nil {
			return 0, fmt.Errorf("stat gateway log: %w", statErr)
		}

		rotated = !os.SameFile(pathInfo, info)
		l.size = info.Size()
	}

	if rotated || l.size+int64(len(data)) > gatewayLogLimit {
		err := l.file.Close()
		if err != nil {
			return 0, fmt.Errorf("close gateway log: %w", err)
		}

		if !rotated {
			// A peer can still rotate between stat and rename. The cap can
			// be exceeded by one line per racing client.
			err = os.Rename(l.path, l.path+gatewayLogBackup)
		}

		if err != nil {
			return 0, fmt.Errorf("rotate gateway log: %w", err)
		}

		err = l.reopen()
		if err != nil {
			return 0, fmt.Errorf("reopen gateway log: %w", err)
		}
	}

	written, err := l.file.Write(data)
	l.size += int64(written)

	if err != nil {
		return written, fmt.Errorf("write gateway log: %w", err)
	}

	return written, nil
}

func (l *rotatingLog) Close() error {
	l.mu.Lock()
	defer l.mu.Unlock()

	err := l.file.Close()
	if err != nil {
		return fmt.Errorf("close gateway log: %w", err)
	}

	return nil
}

func (l *rotatingLog) reopen() error {
	err := os.MkdirAll(filepath.Dir(l.path), gatewayLogDirMode)
	if err != nil {
		return fmt.Errorf("open gateway log: %w", err)
	}

	l.size = 0

	info, statErr := os.Stat(l.path)
	if statErr == nil {
		l.size = info.Size()
	}

	l.file, err = os.OpenFile(l.path, os.O_WRONLY|os.O_CREATE|os.O_APPEND, gatewayLogFileMode)
	if err != nil {
		return fmt.Errorf("open gateway log: %w", err)
	}

	return nil
}

// gatewayLogPath is the client log file under the state directory, or "" without one.
func gatewayLogPath() string {
	dir := mcpStateDir()
	if dir == "" {
		return ""
	}

	return filepath.Join(dir, mcpServerName, gatewayLogName)
}

// openLog sends one debug line per event to the log file. It returns the close function.
func (g *mcpGateway) openLog(path string) func() {
	log, err := openRotatingLog(path)
	if err != nil {
		return func() {}
	}

	opts := new(slog.HandlerOptions)
	opts.Level = slog.LevelDebug
	g.events, g.logPath = slog.New(slog.NewTextHandler(log, opts)), path

	return func() { _ = log.Close() }
}

// record counts the outcome of one event and logs it without the payload.
func (g *mcpGateway) record(outcome, delivery string) {
	g.mu.Lock()
	defer g.mu.Unlock()

	switch outcome {
	case gatewayDelivered:
		g.outcomes.Delivered++
	case gatewayDuplicate:
		g.outcomes.Duplicate++
	default:
		g.outcomes.Failed++
	}

	if g.events != nil {
		g.events.Debug("gateway event", "outcome", outcome, "delivery", delivery)
	}
}
