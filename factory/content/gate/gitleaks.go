// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package gate

import (
	"context"
	"errors"

	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

// errNoLeaks is the cause of a gitleaks exit that reports a leak but names none.
var errNoLeaks = errors.New("gate: gitleaks exited 1 with an empty report")

// Gitleaks is a write.Scanner over the gitleaks binary at Exe. Config is the
// configuration file and Root the directory it runs in, so the config's
// extended path resolves.
type Gitleaks struct {
	Runner Runner
	Exe    string
	Config string
	Root   string
}

// leak is the part of a gitleaks finding that a finding keeps. The tool's keys
// are in Pascal case, which encoding/json matches without regard to case.
type leak struct {
	RuleID    string `json:"ruleId"`
	StartLine int    `json:"startLine"`
}

// Scan pipes text through gitleaks and reports each leak by rule and line.
// The report is redacted, and a finding never carries the secret.
func (g Gitleaks) Scan(ctx context.Context, text []byte, _ ref.Visibility) ([]write.Finding, error) {
	args := []string{
		"stdin", "--config", g.Config, "--report-format", "json", "--report-path", "-",
		"--redact", "--no-banner", "--log-level", "error",
	}

	var leaks []leak

	code, err := report(ctx, g.Runner, Cmd{g.Exe, args, g.Root, text}, &leaks, 0, 1)
	if err != nil {
		return nil, err
	}

	if code != 0 && len(leaks) == 0 {
		return nil, errNoLeaks
	}

	findings := make([]write.Finding, 0, len(leaks))
	for _, found := range leaks {
		findings = append(findings, write.Finding{Rule: found.RuleID, Line: found.StartLine})
	}

	return findings, nil
}
