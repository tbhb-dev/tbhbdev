// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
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
	size int
	mu   sync.Mutex
}

func openRotatingLog(path string) (*rotatingLog, error) {
	log := &rotatingLog{path: path}

	return log, log.reopen()
}

func (l *rotatingLog) reopen() error {
	err := os.MkdirAll(filepath.Dir(l.path), gatewayLogDirMode)
	if err != nil {
		return err //nolint:wrapcheck // The caller only checks whether the log opened.
	}

	file, err := os.OpenFile(l.path, os.O_WRONLY|os.O_CREATE|os.O_APPEND, gatewayLogFileMode)
	if err != nil {
		return err //nolint:wrapcheck // The caller only checks whether the log opened.
	}

	info, err := file.Stat()
	if err != nil {
		file.Close()

		return err //nolint:wrapcheck // The caller only checks whether the log opened.
	}

	l.file, l.size = file, int(info.Size())

	return nil
}

func (l *rotatingLog) Write(data []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()

	if l.size+len(data) > gatewayLogLimit {
		l.file.Close()

		err := os.Rename(l.path, l.path+gatewayLogBackup)
		if err == nil {
			err = l.reopen()
		}

		if err != nil {
			return 0, err //nolint:wrapcheck // The logger drops lines it cannot write.
		}
	}

	n, err := l.file.Write(data)
	l.size += n

	return n, err //nolint:wrapcheck // The logger drops lines it cannot write.
}

func (l *rotatingLog) Close() error {
	l.mu.Lock()
	defer l.mu.Unlock()

	return l.file.Close() //nolint:wrapcheck // Closing the log is best effort.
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

	return func() { log.Close() }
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
