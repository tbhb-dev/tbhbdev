// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"context"
	"errors"
	"log/slog"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync/atomic"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/spool"
)

const (
	statusInterval  = 30 * time.Second
	signedOutLimit  = 2
	checkTimeout    = 30 * time.Second
	readingInterval = 15 * time.Minute
	sessionLifetime = 6 * 24 * time.Hour
	execInterval    = 5 * time.Minute
	execTimeout     = 30 * time.Minute
	restartWindow   = time.Hour
	restartMaximum  = 5
	restartSkew     = time.Minute
)

const (
	reasonRestartLimit       = "restart_limit"
	reasonReadingRestart     = "reading_restart"
	reasonReadingUnavailable = "reading_unavailable"
)

// Clock lets tests advance scheduling without running real vendor sessions.
type Clock interface {
	Now() time.Time
	After(delay time.Duration) <-chan time.Time
}

type wallClock struct{}

func (wallClock) Now() time.Time                             { return time.Now() }
func (wallClock) After(delay time.Duration) <-chan time.Time { return time.After(delay) }

// Runner runs one alias and publishes only fixed status fields. The alias lock file records the lock.
type Runner struct {
	sys     system
	Clock   Clock
	Options Options
}

type running struct {
	logger         *slog.Logger
	started        time.Time
	nextStatus     time.Time
	snapshotAt     time.Time
	readingAt      time.Time
	nextExec       time.Time
	checkAt        time.Time
	nextCheck      time.Time
	clock          Clock
	sys            system
	check          *process
	child          *process
	alias          *os.Root
	root           *os.Root
	options        Options
	status         spool.SessionStatus
	warning        atomic.Bool
	readingRestart bool
	signedOutCount int
}

// Run returns zero for a signed-out or unapproved account and one for other ends. It logs through the context's logger.
func (r Runner) Run(ctx context.Context) int {
	options := r.Options
	state := r.begin(ctx)

	if !options.validRun() {
		return state.setupFailed()
	}

	root, err := spool.SessionRoot(options.SpoolDir)
	if err != nil {
		return state.setupFailed()
	}
	defer root.Close()

	state.root = root

	alias, err := options.openAlias()
	if err != nil {
		return state.setupFailed()
	}
	defer alias.Close()

	state.alias = alias

	if checkDirectories(alias, options.Vendor) != nil {
		return state.setupFailed()
	}

	lock, err := lockAlias(alias)
	if err != nil {
		return state.setupFailed()
	}
	defer lock.Close()

	state.status.Phase, state.status.Reason = phaseChecking, reasonNone
	if state.loadRestarts() != nil {
		// Publishing would replace the unreadable history with an empty one and reset the restart budget.
		return state.setupFailed()
	}

	if code, done := state.initialApproval(); done {
		return code
	}

	defer state.stopChildren()

	return state.loop(ctx)
}

func (options Options) validRun() bool {
	return options.Valid() && options.hasExporter() && filepath.IsAbs(options.SpoolDir) &&
		len(strings.Fields(options.Prompt)) == 1 && !strings.ContainsAny(options.Prompt, "\x00\r\n\t ") &&
		!strings.HasPrefix(options.Prompt, "-")
}

func (s *running) initialApproval() (int, bool) {
	stopped, err := spool.Stopped(s.root, s.options.Account)
	if err != nil {
		return 1, true
	}

	if stopped {
		return 0, false
	}

	return s.checkApproval()
}

func (s *running) checkApproval() (int, bool) {
	approved, err := s.options.Approved()
	if err != nil {
		return s.finish(1, reasonApproval), true
	}

	if !approved {
		s.stopChildren()

		return s.finish(0, "not_approved"), true
	}

	return 0, false
}

func (s *running) loadRestarts() error {
	previous, err := spool.ReadSession(s.root, s.options.Vendor, s.options.Account)
	if err != nil {
		return ErrArguments
	}

	latest := s.clock.Now().Add(restartSkew)
	cutoff := s.clock.Now().Add(-restartWindow)

	for _, at := range previous.Restarts {
		if !at.After(latest) && !at.Before(cutoff) {
			s.status.Restarts = append(s.status.Restarts, at)
		}
	}

	if previous.Phase == phaseRunning || previous.Phase == phaseChecking {
		s.status.Restarts = append(s.status.Restarts, s.clock.Now())
	}

	return nil
}

func (s *running) loop(ctx context.Context) int {
	for {
		code, done := s.step(ctx)
		if done {
			return code
		}

		select {
		case <-ctx.Done():
			return s.finish(1, reasonInterrupted)
		case <-s.clock.After(time.Second):
		}
	}
}

func (s *running) publish(phase, reason string) error {
	s.status.Restarts = s.status.Restarts[max(0, len(s.status.Restarts)-spool.MaxRestartHistory):]

	s.status.Time = s.clock.Now().UTC()
	s.status.Phase, s.status.Reason = phase, reason
	s.status.LoginExpiring = s.warning.Load()
	s.nextStatus = s.clock.Now().Add(statusInterval)

	if spool.WriteSession(s.root, s.status) != nil {
		return ErrArguments
	}

	return nil
}

func (s *running) finish(code int, reason string) int {
	s.stopChildren()

	if code == 1 && reason != reasonRestartLimit {
		// An operator interrupt and a failed state or approval read aren't failures of the child, so they don't
		// spend the restart budget.
		if !slices.Contains([]string{"child_exit", reasonInterrupted, reasonApproval, "invalid_state"}, reason) {
			s.status.Restarts = append(s.status.Restarts, s.clock.Now())
		}

		if s.limitReached() {
			reason = reasonRestartLimit
		}
	}

	s.logEnd(code, reason)

	if s.publish(phaseStopped, reason) != nil {
		return 1
	}

	return code
}

func (s *running) stopChildren() {
	s.child.terminate()
	s.child = nil
	s.check.terminate()
	s.check = nil
}

func (s *running) step(ctx context.Context) (int, bool) {
	stopped, err := spool.Stopped(s.root, s.options.Account)
	if err != nil {
		return s.finish(1, "invalid_state"), true
	}

	if stopped {
		return s.idleStop()
	}

	if ctx.Err() != nil {
		return s.finish(1, reasonInterrupted), true
	}

	code, done := s.checkApproval()
	if done {
		return code, true
	}

	if s.child == nil && s.limitReached() {
		return s.finish(1, reasonRestartLimit), true
	}

	if s.status.Reason == "operator_stop" {
		s.nextCheck = time.Time{}
		s.nextExec = time.Time{}
	}

	code, done = s.statusCheck()
	if done {
		return code, true
	}

	if s.child != nil {
		code, done = s.observeChild()
		if done {
			return code, true
		}
	}

	if !s.clock.Now().Before(s.nextStatus) || s.status.LoginExpiring != s.warning.Load() {
		if s.publish(s.status.Phase, s.status.Reason) != nil {
			return 1, true
		}
	}

	return 0, false
}

func (s *running) idleStop() (int, bool) {
	s.stopChildren()

	// A stop clears the missed-reading count.
	s.readingRestart = false

	if s.status.Reason == "operator_stop" && s.clock.Now().Before(s.nextStatus) {
		return 0, false
	}

	return 1, s.publish(phaseIdle, "operator_stop") != nil
}

func (s *running) limitReached() bool {
	cutoff := s.clock.Now().Add(-restartWindow)

	var recent []time.Time

	for _, at := range s.status.Restarts {
		if !at.Before(cutoff) {
			recent = append(recent, at)
		}
	}

	s.status.Restarts = recent

	return len(recent) >= restartMaximum
}

func (s *running) observeChild() (int, bool) {
	select {
	case err := <-s.child.done:
		return s.childEnded(err)
	default:
	}

	if s.options.Vendor != vendorClaude {
		if s.clock.Now().Sub(s.started) >= execTimeout {
			s.child.terminate()

			return s.childEnded(errExecTimeout)
		}

		return 0, false
	}

	return s.considerRestart()
}

func (s *running) childEnded(err error) (int, bool) {
	s.child.closeTerminal()

	s.child = nil
	if s.options.Vendor == vendorClaude || err != nil {
		s.status.Restarts = append(s.status.Restarts, s.clock.Now())

		return s.finish(1, "child_exit"), true
	}

	if s.sys.cleanRollouts(s.alias, s.clock.Now()) != nil {
		return s.finish(1, "cleanup_failed"), true
	}

	return 1, s.publish(phaseIdle, reasonNone) != nil
}

func (s *running) considerRestart() (int, bool) {
	observed, err := spool.SnapshotTime(s.root, s.options.Vendor, s.options.Account)
	if err != nil {
		return s.finish(1, "invalid_snapshot"), true
	}

	if observed.After(s.snapshotAt) && observed.After(s.readingAt) {
		s.readingAt = observed
		s.readingRestart = false
	}

	if observed.After(s.snapshotAt) {
		s.snapshotAt = observed
	}

	reason := ""
	if s.clock.Now().Sub(s.started) >= sessionLifetime {
		reason = "scheduled_restart"
	}

	if s.clock.Now().Sub(s.readingAt) >= readingInterval {
		reason = reasonReadingRestart
		if s.readingRestart {
			reason = reasonReadingUnavailable
		}

		s.readingRestart = true
		s.readingAt = s.clock.Now()
	}

	if reason != "" {
		s.stopChildren()
		s.status.Restarts = append(s.status.Restarts, s.clock.Now())

		if s.limitReached() {
			return s.finish(1, reasonRestartLimit), true
		}

		s.nextCheck = s.clock.Now().Add(statusInterval)
		if s.publish(phaseChecking, reason) != nil {
			return 1, true
		}
	}

	return 0, false
}

// exitCoder avoids exposing the process error, which can contain paths.
type exitCoder interface{ ExitCode() int }

func exitCode(err error) int {
	var coder exitCoder
	if errors.As(err, &coder) {
		return coder.ExitCode()
	}

	return -1
}

var errExecTimeout = errors.New("execution timed out")

var errSettingsRefused = errors.New("the settings file was refused")

// errCleanupIncomplete is the result of a child that ended cleanly while a recorded descendant couldn't be read.
var errCleanupIncomplete = errors.New("a descendant could not be checked")
