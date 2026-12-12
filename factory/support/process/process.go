// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package process runs child commands for factory tools with caller-supplied streams.
//
// # Production callers
//
// factory/cli/internal/adapters/cuevet, factory/deploy/cmd/tbhbdev-deploy,
// factory/support/git, factory/support/ssh.
//
// # Test callers
//
// factory/api/cmd/tbhbdev-api, factory/support/git, factory/support/process,
// factory/support/process/processtest. The last package also imports process in
// its test-only runner implementation.
//
// # Planned consumers
//
// The tbhbdev-next credential adapter that runs gh and the ports of command
// wrappers.
package process

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os/exec"
)

// Command describes a child process. Args excludes the executable. A nil Env
// inherits the parent environment. Nil streams are connected to the null device.
type Command struct {
	Stdin  io.Reader
	Stdout io.Writer
	Stderr io.Writer
	Path   string
	Args   []string
	Env    []string
}

// Runner executes commands directly. Its zero value is ready to use.
type Runner struct{}

// Run waits for the child to exit. The caller selects a trusted executable.
// Errors from a nonzero exit or signal wrap an *exec.ExitError. When the context
// stops the child, the error also matches context.Canceled or context.DeadlineExceeded.
func (Runner) Run(ctx context.Context, command Command) error {
	// #nosec G204 -- The caller selects the executable and supplies arguments directly.
	child := exec.CommandContext(ctx, command.Path, command.Args...)
	child.Env = command.Env
	child.Stdin = command.Stdin
	child.Stdout = command.Stdout
	child.Stderr = command.Stderr

	var canceled bool

	kill := child.Cancel
	child.Cancel = func() error {
		err := kill()
		canceled = err == nil

		return err
	}

	err := child.Run()
	if err == nil {
		return nil
	}

	if canceled {
		err = errors.Join(ctx.Err(), err)
	}

	return fmt.Errorf("run %q: %w", command.Path, err)
}
