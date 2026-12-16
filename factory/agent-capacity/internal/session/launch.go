// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package session

import (
	"errors"
	"os"
)

func (s *running) statusCheck() (int, bool) {
	if s.check != nil {
		return s.pollStatusCheck()
	}

	due := !s.clock.Now().Before(s.nextCheck)

	execDue := s.options.Vendor == vendorCodex && s.child == nil && !s.clock.Now().Before(s.nextExec)
	if !due && !execDue {
		return 0, false
	}

	// The directories were checked at the start of the run, and a link could have replaced one since.
	if checkDirectories(s.alias, s.options.Vendor) != nil {
		return s.finish(1, "status_failed"), true
	}

	args := []string{"auth", "status"}
	if s.options.Vendor == vendorCodex {
		args = []string{commandLogin, "status"}
	}

	child, err := s.sys.start(s.options.command(args...), false, &s.warning)
	if err != nil {
		return s.finish(1, "status_failed"), true
	}

	s.check = child

	s.checkAt = s.clock.Now()
	if s.child == nil && s.publish(phaseChecking, reasonNone) != nil {
		return 1, true
	}

	return 0, false
}

func (s *running) pollStatusCheck() (int, bool) {
	select {
	case err := <-s.check.done:
		s.check.closeTerminal()

		s.check = nil
		if err != nil {
			return s.statusFailure(err)
		}

		s.signedOutCount = 0

		s.nextCheck = s.clock.Now().Add(statusInterval)
		if s.child == nil && !s.clock.Now().Before(s.nextExec) {
			return s.launchAfterCheck()
		}

		if s.child == nil && s.options.Vendor == vendorCodex && s.publish(phaseIdle, reasonNone) != nil {
			return 1, true
		}
	default:
		if s.clock.Now().Sub(s.checkAt) >= checkTimeout {
			s.stopChildren()

			return s.finish(1, "status_failed"), true
		}
	}

	return 0, false
}

// launchAfterCheck starts the child once a status check passes. A settings file the runner refuses gets its own
// reason, so it reads differently from a child that couldn't start.
func (s *running) launchAfterCheck() (int, bool) {
	err := s.launch()
	if errors.Is(err, errSettingsRefused) {
		return s.finish(1, "settings_refused"), true
	}

	if err != nil {
		return s.finish(1, "start_failed"), true
	}

	return 0, false
}

func (s *running) statusFailure(err error) (int, bool) {
	restarted := s.child != nil

	s.stopChildren()

	if restarted && exitCode(err) == 1 {
		s.status.Restarts = append(s.status.Restarts, s.clock.Now())
		if s.limitReached() {
			return s.finish(1, reasonRestartLimit), true
		}
	}

	if exitCode(err) == 1 {
		s.signedOutCount++
		if s.signedOutCount >= signedOutLimit {
			return s.finish(0, "signed_out"), true
		}

		s.nextCheck = s.clock.Now().Add(statusInterval)
		// An idle Codex runner keeps a later exec time.
		if restarted || s.nextExec.Before(s.nextCheck) {
			s.nextExec = s.nextCheck
		}

		if s.publishAfterFailure(restarted) != nil {
			return 1, true
		}

		return 0, false
	}

	return s.finish(1, "status_failed"), true
}

// publishAfterFailure reports the phase after one failed status check.
func (s *running) publishAfterFailure(restarted bool) error {
	if restarted {
		return s.publish(phaseChecking, reasonNone)
	}

	if s.options.Vendor == vendorCodex {
		return s.publish(phaseIdle, reasonNone)
	}

	return nil
}

func codexExecArgs(prompt string) []string {
	return []string{
		commandExec, "-m", "gpt-6.1-sol", "--skip-git-repo-check", "--sandbox", "read-only",
		"-c", `approval_policy="never"`, prompt,
	}
}

func (s *running) launch() error {
	// Directories are checked before every start, because a link may have replaced one since the last start.
	if checkDirectories(s.alias, s.options.Vendor) != nil {
		return ErrArguments
	}

	// A start that can't list processes would never record a descendant, and the cleanup would report success. The
	// start fails first and the run stops.
	_, err := os.Stat(s.sys.listing().Path)
	if err != nil {
		return ErrArguments
	}

	if s.options.Vendor == vendorClaude {
		command := statusCommand(s.options.Exporter, s.options.Account, s.options.SpoolDir, "--source")
		legacy := statusCommand(s.options.Exporter, s.options.Account, s.options.SpoolDir, "--account")

		if checkSettings(s.alias, command, legacy) != nil {
			return errSettingsRefused
		}
	}

	args := []string{"--model", "claude-haiku-5-5", "/loop 5m " + s.options.Prompt}
	if s.options.Vendor == vendorCodex {
		args = codexExecArgs(s.options.Prompt)
	}

	child, err := s.sys.start(s.options.command(args...), s.options.Vendor == vendorClaude, &s.warning)
	if err != nil {
		return err
	}

	s.child = child
	s.started = s.clock.Now()

	s.nextExec = s.started.Add(execInterval)
	// Each child starts its own reading window.
	s.readingAt = s.started

	return s.publish(phaseRunning, reasonNone)
}
