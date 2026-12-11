// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package gate

import (
	"context"
	"errors"
	"fmt"
	"os"
	"path/filepath"

	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

// Vale is a write.Linter over the Vale binary at Exe. Root is the directory
// that holds the profile's configuration file.
type Vale struct {
	Runner Runner
	Exe    string
	Root   string
}

// valeAlert is the part of a Vale alert that a finding keeps. Vale spells its
// keys in Pascal case, which encoding/json matches without regard to case.
type valeAlert struct {
	Check string `json:"check"`
	Line  int    `json:"line"`
}

// Lint writes text to the profile's section path in a temporary directory, so
// the configuration's globs match it, and reports each error Vale finds. A
// profile without a configuration file runs nothing.
func (v Vale) Lint(ctx context.Context, profile kind.LintProfile, text []byte) ([]write.Finding, error) {
	if profile.ValePath == "" {
		return nil, nil
	}

	dir, err := os.MkdirTemp("", "gate-vale-")
	if err != nil {
		return nil, fmt.Errorf("gate: vale: %w", err)
	}

	findings, err := v.lintIn(ctx, dir, profile, text)

	return findings, errors.Join(err, os.RemoveAll(dir))
}

// lintIn lints text as the profile's section path under dir. Vale runs from dir
// and gets the section path relative to it, so the configuration's exact-path
// sections, such as the pull request draft's heading exemption, match.
func (v Vale) lintIn(ctx context.Context, dir string, profile kind.LintProfile, text []byte) ([]write.Finding, error) {
	file := filepath.Join(dir, profile.ValeSection)

	err := os.MkdirAll(filepath.Dir(file), 0o700)
	if err == nil {
		err = os.WriteFile(file, text, 0o600)
	}

	if err != nil {
		return nil, fmt.Errorf("gate: vale: %w", err)
	}

	config := filepath.Join(v.Root, profile.ValePath)
	args := []string{"--config", config, "--output=JSON", "--minAlertLevel=error", profile.ValeSection}

	var alerts map[string][]valeAlert

	_, err = report(ctx, v.Runner, Cmd{v.Exe, args, dir, nil}, &alerts, 0, 1)
	if err != nil {
		return nil, err
	}

	var findings []write.Finding

	for _, found := range alerts {
		for _, alert := range found {
			findings = append(findings, write.Finding{Rule: alert.Check, Line: alert.Line})
		}
	}

	return findings, nil
}
