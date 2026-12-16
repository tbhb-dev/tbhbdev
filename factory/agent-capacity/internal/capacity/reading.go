// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package capacity validates plan readings and reads registered sources.
package capacity

import (
	"errors"
	"math"
	"regexp"
	"time"
)

// Reading describes one plan window. Sources convert percentages to ratios.
type Reading struct {
	//exhaustruct:optional
	Tokens     map[string][4]int64 // Per model: input, output, cache read, cache write.
	ResetAt    time.Time
	ObservedAt time.Time
	Vendor     string
	Window     string
	Bucket     string
	Account    string
	Source     string
	//exhaustruct:optional
	Kind      Kind
	UsedRatio float64
	//exhaustruct:optional
	TokensOnly bool // Tokens over a rolling window ending at ObservedAt: no utilization or reset time.
}

// Kind describes how the capacity source is billed.
type Kind string

// Supported capacity source kinds.
const (
	Subscription Kind = "subscription"
	API          Kind = "api"
)

// Valid recognizes the supported kinds.
func (kind Kind) Valid() bool { return kind == Subscription || kind == API }

// WithDefault treats readings and snapshots that predate kind as subscriptions.
func (kind Kind) WithDefault() Kind {
	if kind == "" {
		return Subscription
	}

	return kind
}

// WindowTokenBytes bounds token scans across all windows in one source collection.
const WindowTokenBytes = 64 * 1024 * 1024

// CodexWeeklyWindow is the duration of the weekly Codex usage window.
const CodexWeeklyWindow = 7 * 24 * time.Hour

// Source names identify the passive input format.
const (
	ClaudeStatusline   = "claude_statusline"
	ClaudeTranscript   = "claude_transcript"
	CodexProbe         = "codex_probe"
	CodexRollout       = "codex_rollout"
	AGYStatusline      = "agy_statusline"
	statuslineFreshFor = 10 * time.Minute
	probeFreshFor      = 30 * time.Minute
	retainedFor        = 6 * time.Hour
)

// ErrInvalidReading contains no input values and is safe to classify in logs.
var ErrInvalidReading = errors.New("invalid reading")

var accountAlias = regexp.MustCompile(`^[a-z0-9][a-z0-9_-]{0,31}$`)

// Validate rejects unknown labels, private source identifiers and invalid ratios.
func (r Reading) Validate() error {
	if !accountAlias.MatchString(r.Account) || !r.Kind.WithDefault().Valid() {
		return ErrInvalidReading
	}

	if math.IsNaN(r.UsedRatio) || r.UsedRatio < 0 || r.UsedRatio > 1 {
		return ErrInvalidReading
	}

	switch r.Vendor {
	case "anthropic", "openai", "google":
	default:
		return ErrInvalidReading
	}

	switch r.Window {
	case "5h", "7d", "7d_opus", "7d_sonnet", "other":
	default:
		return ErrInvalidReading
	}

	switch r.Source {
	case ClaudeStatusline, ClaudeTranscript, CodexRollout, CodexProbe, AGYStatusline:
	default:
		return ErrInvalidReading
	}

	switch r.Bucket {
	case "", "gemini", "3p":
	default:
		return ErrInvalidReading
	}

	return nil
}

// Freshness returns a nonnegative age and fresh, carried or dropped.
// Readings marked dropped must not produce metric points. A reading older
// than the retention period stays carried until its reset time passes, so an
// account with no running session keeps its last value and its age.
func Freshness(reading Reading, now time.Time) (time.Duration, string) {
	age := max(now.Sub(reading.ObservedAt), 0)
	if age > retainedFor && !reading.ResetAt.After(now) {
		return age, "dropped"
	}

	limit := statuslineFreshFor
	if reading.Source == CodexRollout || reading.Source == AGYStatusline || reading.Source == CodexProbe {
		limit = probeFreshFor
	}

	if age <= limit {
		return age, "fresh"
	}

	return age, "carried"
}

// Observe applies Freshness and then the reset rule. A reading whose reset
// time has passed describes a window that began again, so the result reads 0
// with freshness reset. Rolling token readings and readings without a reset
// time keep the label from Freshness.
func Observe(reading Reading, now time.Time) (Reading, time.Duration, string) {
	age, label := Freshness(reading, now)
	if reading.TokensOnly || reading.ResetAt.IsZero() || reading.ResetAt.After(now) {
		return reading, age, label
	}

	reading.UsedRatio = 0

	return reading, age, "reset"
}
