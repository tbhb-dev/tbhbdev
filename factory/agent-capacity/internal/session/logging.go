// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"context"
	"log/slog"
)

type loggerKey struct{}

// WithLogger returns a context whose runner logs go to the logger. The logger rides in the context so the runner
// keeps its two fields, and a context without one discards the records.
func WithLogger(ctx context.Context, logger *slog.Logger) context.Context {
	return context.WithValue(ctx, loggerKey{}, logger)
}

func loggerFrom(ctx context.Context) *slog.Logger {
	logger, ok := ctx.Value(loggerKey{}).(*slog.Logger)
	if !ok {
		return slog.New(slog.DiscardHandler)
	}

	return logger
}

// setupFailed logs the failure of a run that never reached its loop and returns the failing exit code.
func (s *running) setupFailed() int {
	s.logEnd(1, "setup_failed")

	return 1
}

// logEnd records how the session ended. Exit code one is a failure, and zero is a stay-down that isn't one.
func (s *running) logEnd(code int, reason string) {
	logger := s.logger
	if logger == nil {
		// Tests build the state without a run, so no logger is set.
		logger = slog.New(slog.DiscardHandler)
	}

	if code == 1 {
		logger.Error("session failed", "vendor", s.status.Vendor, "account", s.status.Alias, "reason", reason)

		return
	}

	logger.Info("session finished", "vendor", s.status.Vendor, "account", s.status.Alias, "reason", reason)
}
