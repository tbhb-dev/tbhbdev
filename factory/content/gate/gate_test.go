// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package gate_test

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os/exec"
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/gate"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

var errMissing = errors.New("executable file not found")

const (
	valeName     = "vale"
	cogName      = "cog"
	gitleaksName = "gitleaks"
	valeConfig   = ".vale.ini"
)

var _ error = (*exec.ExitError)(nil)

// noLint is a profile that names no linter.
func noLint() kind.LintProfile {
	var profile kind.LintProfile

	return profile
}

// script is a Runner that answers every call alike.
type script struct {
	err  error
	out  string
	code int
}

func (s script) Run(context.Context, gate.Cmd) ([]byte, int, error) {
	return []byte(s.out), s.code, s.err
}

// execRunner runs a real process, as the host's runner does.
type execRunner struct{}

func (execRunner) Run(_ context.Context, cmd gate.Cmd) ([]byte, int, error) {
	var proc exec.Cmd

	proc.Path, proc.Args, proc.Dir = cmd.Path, append([]string{cmd.Path}, cmd.Args...), cmd.Dir
	proc.Stdin = bytes.NewReader(cmd.Stdin)

	out, err := proc.Output()
	if exit, ok := errors.AsType[*exec.ExitError](err); ok {
		return out, exit.ExitCode(), nil
	}

	if err != nil {
		return nil, 0, fmt.Errorf("run %s: %w", cmd.Path, err)
	}

	return out, 0, nil
}

// check runs the named runner over text on runner.
func check(t *testing.T, name string, runner gate.Runner, text string) ([]write.Finding, error) {
	t.Helper()

	profile := kind.LintProfile{ValePath: valeConfig, ValeSection: "a/draft.md", CSpell: false, Rumdl: false}
	body := []byte(text)

	var (
		findings []write.Finding
		err      error
	)

	switch name {
	case valeName:
		findings, err = gate.Vale{Runner: runner, Exe: valeName, Root: t.TempDir()}.Lint(t.Context(), profile, body)
	case cogName:
		findings, err = gate.Cog{Runner: runner, Exe: cogName}.Lint(t.Context(), profile, body)
	default:
		scanner := gate.Gitleaks{Runner: runner, Exe: gitleaksName, Config: "c.toml", Root: ""}
		findings, err = scanner.Scan(t.Context(), body, ref.Public)
	}

	if err != nil {
		return nil, fmt.Errorf("check %s: %w", name, err)
	}

	return findings, nil
}

func TestScriptedRunners(t *testing.T) {
	t.Parallel()

	two := `{"x": [{"Check": "S.Rule", "Line": 3}, {"Check": "S.Other", "Line": 5}]}`
	leak := `[{"RuleID": "github-pat", "StartLine": 2}]`
	both := []write.Finding{{Rule: "S.Rule", Line: 3}, {Rule: "S.Other", Line: 5}}
	tests := []struct {
		err               error
		name, runner, out string
		want              []write.Finding
		code              int
		fail              bool
	}{
		{nil, "vale findings", valeName, two, both, 1, false},
		{nil, "vale clean", valeName, "{}", nil, 0, false},
		{errMissing, "vale missing", valeName, "", nil, 0, true},
		{nil, "vale crash", valeName, "", nil, 2, true},
		{nil, "gitleaks leak", gitleaksName, leak, []write.Finding{{Rule: "github-pat", Line: 2}}, 1, false},
		{nil, "gitleaks clean", gitleaksName, "[]", []write.Finding{}, 0, false},
		{nil, "gitleaks bad config", gitleaksName, "", nil, 1, true},
		{errMissing, "gitleaks missing", gitleaksName, "", nil, 0, true},
		{nil, "cog refusal", cogName, "", []write.Finding{{Rule: cogName, Line: 1}}, 1, false},
		{nil, "cog accepts", cogName, "", nil, 0, false},
		{errMissing, "cog missing", cogName, "", nil, 0, true},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			got, err := check(t, test.runner, script{err: test.err, out: test.out, code: test.code}, "text")
			if (err != nil) != test.fail {
				t.Fatalf("error = %v, want failure %v", err, test.fail)
			}

			if !slices.Equal(got, test.want) {
				t.Errorf("findings = %v, want %v", got, test.want)
			}
		})
	}
}
