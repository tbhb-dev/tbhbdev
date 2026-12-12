// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package processtest provides a recording process runner for factory tests.
//
// # Production callers
//
// None.
//
// # Test callers
//
// factory/support/process/processtest.
//
// # Planned consumers
//
// Tests of the tbhbdev-next ports that use the shared process runner.
package processtest

import (
	"context"
	"fmt"
	"slices"
	"sync"

	"go.tbhb.dev/tbhbdev/factory/support/process"
)

// Runner records commands for tests. Its zero value is ready to use.
type Runner struct {
	calls []process.Command
	mu    sync.Mutex
}

// Run records a command without starting a child or touching its streams.
func (r *Runner) Run(ctx context.Context, command process.Command) error {
	r.mu.Lock()
	defer r.mu.Unlock()

	r.calls = append(r.calls, cloneCommand(command))

	err := ctx.Err()
	if err != nil {
		return fmt.Errorf("record command: %w", err)
	}

	return nil
}

// Calls returns a snapshot in recorded order. Stream bindings are shared with
// the caller. The argument and environment slices are independent copies.
func (r *Runner) Calls() []process.Command {
	r.mu.Lock()
	defer r.mu.Unlock()

	calls := make([]process.Command, len(r.calls))
	for i, command := range r.calls {
		calls[i] = cloneCommand(command)
	}

	return calls
}

func cloneCommand(command process.Command) process.Command {
	command.Args = slices.Clone(command.Args)
	command.Env = slices.Clone(command.Env)

	return command
}
