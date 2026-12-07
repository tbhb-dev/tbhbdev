// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package processtest is a recording [process.Runner] for tests. It never
// starts a process.
package processtest

import (
	"context"
	"fmt"
	"io"
	"slices"
	"sync"

	"go.tbhb.dev/tbhbdev/factory/x/process"
)

// Call is one recorded Run.
type Call struct {
	Name  string
	Dir   string
	Stdin string
	Args  []string
	Env   []string
}

// Fake records each call and answers it with a fixed reply.
type Fake struct {
	// Err is returned from every Run.
	Err error
	// Stdout and Stderr are written to the call's streams.
	Stdout string
	Stderr string

	mu    sync.Mutex
	calls []Call
}

// Run records cmd, drains its stdin and writes the canned output.
func (f *Fake) Run(_ context.Context, cmd process.Command) error {
	call := Call{
		Name: cmd.Name,
		Dir:  cmd.Dir,
		Args: slices.Clone(cmd.Args),
		Env:  slices.Clone(cmd.Env),
	}

	if cmd.Stdin != nil {
		in, err := io.ReadAll(cmd.Stdin)
		if err != nil {
			return fmt.Errorf("read stdin: %w", err)
		}

		call.Stdin = string(in)
	}

	f.mu.Lock()
	f.calls = append(f.calls, call)
	f.mu.Unlock()

	err := write(cmd.Stdout, f.Stdout)
	if err != nil {
		return err
	}

	err = write(cmd.Stderr, f.Stderr)
	if err != nil {
		return err
	}

	return f.Err
}

// Calls returns the calls recorded so far, oldest first.
func (f *Fake) Calls() []Call {
	f.mu.Lock()
	defer f.mu.Unlock()

	return slices.Clone(f.calls)
}

func write(w io.Writer, s string) error {
	if w == nil {
		return nil
	}

	_, err := io.WriteString(w, s)
	if err != nil {
		return fmt.Errorf("write output: %w", err)
	}

	return nil
}
