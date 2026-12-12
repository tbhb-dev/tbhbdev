// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package errs defines shared structured errors, exit classes, named causes, and
// secret redaction for factory Go command-line tools and libraries.
//
// # Production callers
//
// factory/api/internal/cli, factory/db/internal/cli,
// factory/deploy/cmd/tbhbdev-deploy, factory/dispatcher/internal/cli,
// factory/events/internal/cli, factory/host-health/cmd/host-health,
// factory/support/git, factory/support/output, factory/workflows/internal/cli.
//
// # Test callers
//
// factory/host-health/internal/hosthealth, factory/support/errs,
// factory/support/git, factory/support/output.
//
// # Planned consumers
//
// Ported tbhbdev-next command leaves and domain packages that return structured
// failures.
package errs

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"slices"
	"strings"
)

// Redacted is the replacement token used when masking secrets in text and logs.
const Redacted = "[redacted]"

// ExitClass classifies process exit status across commands.
type ExitClass int

const (
	// ExitOK indicates success or help output.
	ExitOK ExitClass = 0
	// ExitFailure indicates a general, flag, config, budget, deadline, or HTTP failure.
	ExitFailure ExitClass = 1
	// ExitInterrupted indicates user cancellation or guard block.
	ExitInterrupted ExitClass = 2
	// ExitRefused indicates an administrative refusal.
	ExitRefused ExitClass = 3
	// ExitAuth indicates missing credentials or HTTP 401 on an authenticated read.
	ExitAuth ExitClass = 4
	// ExitUsage indicates command-line usage syntax errors in ported commands.
	ExitUsage ExitClass = 64
	// ExitStaleNote indicates a stale note in ported commands.
	ExitStaleNote ExitClass = 75
)

// Int returns the numeric exit status for this exit class.
func (c ExitClass) Int() int {
	return int(c)
}

// Error is the shared structured error type carrying code, message, fix hint, exit class, and cause.
type Error struct {
	Cause     error
	Code      string
	Message   string
	Hint      string
	ExitClass ExitClass
	Reported  bool
}

// Error returns the error message or wrapped cause text.
func (e *Error) Error() string {
	if e.Message != "" {
		return e.Message
	}

	if e.Cause != nil {
		return e.Cause.Error()
	}

	return e.Code
}

// Unwrap returns the underlying cause.
func (e *Error) Unwrap() error {
	return e.Cause
}

// FlagError marks an invalid command-line flag or argument combination.
type FlagError struct {
	Err error
}

// Error returns the underlying flag error text.
func (e *FlagError) Error() string {
	return e.Err.Error()
}

// Unwrap returns the wrapped flag error.
func (e *FlagError) Unwrap() error {
	return e.Err
}

// AuthRequiredError marks a missing credential or authentication failure.
type AuthRequiredError struct {
	Err error
}

// Error returns the underlying authentication error text.
func (e *AuthRequiredError) Error() string {
	return e.Err.Error()
}

// Unwrap returns the wrapped authentication error.
func (e *AuthRequiredError) Unwrap() error {
	return e.Err
}

// StaleNoteError marks a stale note condition in ported commands.
type StaleNoteError struct {
	Err error
}

// Error returns the underlying stale-note error text.
func (e *StaleNoteError) Error() string {
	return e.Err.Error()
}

// Unwrap returns the wrapped stale-note error.
func (e *StaleNoteError) Unwrap() error {
	return e.Err
}

// ChildExitError records the exit status returned by a wrapped child process.
type ChildExitError struct {
	Err  error
	Code int
}

// Error returns the child exit description.
func (e *ChildExitError) Error() string {
	if e.Err != nil {
		return e.Err.Error()
	}

	return fmt.Sprintf("child exited with status %d", e.Code)
}

// Unwrap returns the wrapped child error.
func (e *ChildExitError) Unwrap() error {
	return e.Err
}

// IsReported reports whether any Error in err's unwrap chain has Reported set.
func IsReported(err error) bool {
	for current := err; current != nil; current = errors.Unwrap(current) {
		if structured, ok := errors.AsType[*Error](current); ok {
			if structured.Reported {
				return true
			}

			return IsReported(structured.Cause)
		}
	}

	return false
}

// ExitCode resolves the ExitClass for err according to the command exit contract.
func ExitCode(err error) ExitClass {
	if err == nil {
		return ExitOK
	}

	for current := err; current != nil; {
		structured, ok := errors.AsType[*Error](current)
		if !ok {
			break
		}

		if structured.ExitClass != ExitOK {
			return structured.ExitClass
		}

		current = structured.Cause
	}

	if child, hasChild := errors.AsType[*ChildExitError](err); hasChild {
		return ExitClass(child.Code)
	}

	if _, hasAuth := errors.AsType[*AuthRequiredError](err); hasAuth {
		return ExitAuth
	}

	if _, hasStale := errors.AsType[*StaleNoteError](err); hasStale {
		return ExitStaleNote
	}

	if errors.Is(err, context.Canceled) {
		return ExitInterrupted
	}

	if errors.Is(err, context.DeadlineExceeded) {
		return ExitFailure
	}

	return ExitFailure
}

// Redact replaces every nonempty secret in text with Redacted, longest first.
func Redact(text string, secrets ...string) string {
	if text == "" || len(secrets) == 0 {
		return text
	}

	sorted := make([]string, 0, len(secrets))
	for _, secret := range secrets {
		if secret != "" {
			sorted = append(sorted, secret)
		}
	}

	slices.SortFunc(sorted, func(left, right string) int {
		return len(right) - len(left)
	})

	parts := []string{text}
	for _, secret := range sorted {
		next := make([]string, 0, len(parts))
		for _, part := range parts {
			next = append(next, strings.Split(part, secret)...)
		}

		parts = next
	}

	return strings.Join(parts, Redacted)
}

// Secret is a string wrapper whose formatted, JSON, text, and slog representations are redacted.
type Secret string

// String returns Redacted so fmt formatting never leaks the secret.
func (Secret) String() string {
	return Redacted
}

// GoString returns Redacted so %#v formatting never leaks the secret.
func (Secret) GoString() string {
	return Redacted
}

// MarshalText returns Redacted for text encoding.
func (Secret) MarshalText() ([]byte, error) {
	return []byte(Redacted), nil
}

// MarshalJSON returns Redacted as a JSON string.
func (Secret) MarshalJSON() ([]byte, error) {
	return []byte(`"` + Redacted + `"`), nil
}

// LogValue returns Redacted for structured slog output.
func (Secret) LogValue() slog.Value {
	return slog.StringValue(Redacted)
}
