// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package gate runs the pinned command-line checks of a content write behind
// one Runner port: Vale as a write.Linter, gitleaks as a write.Scanner, and
// cog as a write.Linter for a commit message. The package starts no process
// itself, so the host supplies the Runner and a test can script it.
package gate

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
)

// Cmd is one process to run.
type Cmd struct {
	Path  string
	Args  []string
	Dir   string
	Stdin []byte
}

// Runner runs a Cmd and returns what it wrote and how it exited. It returns
// an error only when the process could not run, such as a missing tool.
type Runner interface {
	Run(ctx context.Context, c Cmd) (stdout []byte, exitCode int, err error)
}

// ErrExit is the cause of a tool that exits with a code its check does not use
// to report findings.
var ErrExit = errors.New("gate: tool failed")

// run runs cmd. A tool reports findings with an exit code in exits, and any
// other exit code is a tool failure.
func run(ctx context.Context, runner Runner, cmd Cmd, exits ...int) ([]byte, int, error) {
	out, code, err := runner.Run(ctx, cmd)
	if err != nil {
		return nil, 0, fmt.Errorf("gate: run %s: %w", cmd.Path, err)
	}

	if !slices.Contains(exits, code) {
		return nil, 0, fmt.Errorf("%w: %s exited %d", ErrExit, cmd.Path, code)
	}

	return out, code, nil
}

// report runs cmd and decodes its JSON output into into, which an empty
// output leaves alone.
func report(ctx context.Context, runner Runner, cmd Cmd, into any, exits ...int) (int, error) {
	out, code, err := run(ctx, runner, cmd, exits...)
	if err != nil {
		return 0, err
	}

	if len(out) == 0 {
		return code, nil
	}

	err = json.Unmarshal(out, into)
	if err != nil {
		return 0, fmt.Errorf("gate: %s report: %w", cmd.Path, err)
	}

	return code, nil
}
