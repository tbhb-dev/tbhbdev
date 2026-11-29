// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"errors"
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
	gatewayLogLock     = ".lock"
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
	file     *os.File
	lockFile *os.File
	path     string
	mu       sync.Mutex
}

func openRotatingLog(path string) (*rotatingLog, error) {
	err := os.MkdirAll(filepath.Dir(path), gatewayLogDirMode)
	if err != nil {
		return nil, fmt.Errorf("open gateway log: %w", err)
	}

	log := &rotatingLog{file: nil, lockFile: nil, path: path, mu: sync.Mutex{}}

	err = log.reopen()
	if err != nil {
		return nil, err
	}

	log.lockFile, err = os.OpenFile(path+gatewayLogLock, os.O_WRONLY|os.O_CREATE, gatewayLogFileMode)
	if err != nil {
		_ = log.file.Close()

		return nil, fmt.Errorf("open gateway log lock: %w", err)
	}

	return log, nil
}

func (l *rotatingLog) Write(data []byte) (int, error) {
	l.mu.Lock()
	defer l.mu.Unlock()

	if l.lockFile == nil {
		return 0, fmt.Errorf("write gateway log: %w", os.ErrClosed)
	}

	err := lockGatewayLog(l.lockFile)
	if err != nil {
		return 0, fmt.Errorf("write gateway log: %w", err)
	}

	written, err := l.writeLocked(data)

	return written, errors.Join(err, unlockGatewayLog(l.lockFile))
}

func (l *rotatingLog) writeLocked(data []byte) (int, error) {
	info, err := l.currentInfo()
	if err != nil {
		return 0, fmt.Errorf("write gateway log: %w", err)
	}

	if info.Size()+int64(len(data)) > gatewayLogLimit {
		_ = l.file.Close()

		err = os.Rename(l.path, l.path+gatewayLogBackup)
		if err == nil {
			err = l.reopen()
		}

		if err != nil {
			return 0, fmt.Errorf("rotate gateway log: %w", err)
		}
	}

	written, err := l.file.Write(data)
	if err != nil {
		return written, fmt.Errorf("write gateway log: %w", err)
	}

	return written, nil
}

func (l *rotatingLog) currentInfo() (os.FileInfo, error) {
	info, fileErr := l.file.Stat()

	pathInfo, pathErr := os.Stat(l.path)
	if fileErr == nil && pathErr == nil && os.SameFile(info, pathInfo) {
		return info, nil
	}

	_ = l.file.Close()

	err := l.reopen()
	if err != nil {
		return nil, err
	}

	info, err = l.file.Stat()

	return info, os.NewSyscallError("stat gateway log", err)
}

func (l *rotatingLog) Close() error {
	l.mu.Lock()
	defer l.mu.Unlock()

	err := errors.Join(l.file.Close(), l.lockFile.Close())
	l.lockFile = nil

	if err != nil {
		return fmt.Errorf("close gateway log: %w", err)
	}

	return nil
}

func (l *rotatingLog) reopen() error {
	file, err := os.OpenFile(l.path, os.O_WRONLY|os.O_CREATE|os.O_APPEND, gatewayLogFileMode)
	if err != nil {
		return fmt.Errorf("open gateway log: %w", err)
	}

	l.file = file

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
