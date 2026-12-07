// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package process runs a child process under a context. Its consumers are
// the factory tools that call git, gh and ssh. Consumers declare a narrower
// interface when they need only part of [Runner].
package process

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os/exec"
	"time"
)

// cancelGrace is how long a canceled child may keep its streams open after the
// kill before Run gives up waiting for them.
const cancelGrace = 2 * time.Second

// Command describes one child process. A nil stream is the null device.
type Command struct {
	Stdin  io.Reader
	Stdout io.Writer
	Stderr io.Writer
	Name   string
	Dir    string
	Args   []string
	// Env is the child's whole environment as KEY=value entries. A nil Env
	// inherits the caller's environment.
	Env []string
}

// Runner runs a [Command] to completion.
type Runner interface {
	// Run waits for the child. A nonzero exit status comes back as an
	// [*ExitError]. A canceled context kills the child and the error wraps
	// the context's cause.
	Run(ctx context.Context, cmd Command) error
}

// ExitError reports a child that exited with a nonzero status.
type ExitError struct {
	Name string
	Code int
}

// Error implements the error interface.
func (e *ExitError) Error() string {
	return fmt.Sprintf("%s exited with status %d", e.Name, e.Code)
}

// Exec is the [Runner] that starts real processes.
type Exec struct{}

// Run starts the child and waits for it.
func (Exec) Run(ctx context.Context, cmd Command) error {
	child := exec.CommandContext(ctx, cmd.Name, cmd.Args...)
	child.Dir = cmd.Dir
	child.Env = cmd.Env
	child.Stdin = cmd.Stdin
	child.Stdout = cmd.Stdout
	child.Stderr = cmd.Stderr
	child.WaitDelay = cancelGrace

	err := child.Run()
	if ctxErr := context.Cause(ctx); ctxErr != nil {
		return fmt.Errorf("run %s: %w", cmd.Name, ctxErr)
	}

	var exitErr *exec.ExitError
	if errors.As(err, &exitErr) {
		return &ExitError{Name: cmd.Name, Code: exitErr.ExitCode()}
	}

	if err != nil {
		return fmt.Errorf("run %s: %w", cmd.Name, err)
	}

	return nil
}
