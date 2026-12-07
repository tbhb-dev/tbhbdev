// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package process_test

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"strings"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/x/process"
)

const childEnv = "PROCESS_TEST_CHILD"

// TestMain turns the test binary into the controlled child when childEnv names
// a mode.
func TestMain(m *testing.M) {
	switch os.Getenv(childEnv) {
	case "":
		os.Exit(m.Run())
	case "echo":
		in, _ := io.ReadAll(os.Stdin)
		fmt.Fprintf(os.Stdout, "out:%s:%s", os.Args[1], in)
		fmt.Fprint(os.Stderr, "err")
		os.Exit(3)
	case "ok":
		os.Exit(0)
	case "block":
		fmt.Fprintln(os.Stdout, "started")
		select {}
	}

	os.Exit(2)
}

func child(t *testing.T, mode string, args ...string) process.Command {
	t.Helper()

	self, err := os.Executable()
	if err != nil {
		t.Fatalf("os.Executable() error = %v", err)
	}

	return process.Command{
		Name: self,
		Args: args,
		Env:  append(os.Environ(), childEnv+"="+mode),
	}
}

func TestExecKeepsStreamsAndExitStatus(t *testing.T) {
	t.Parallel()

	var stdout, stderr bytes.Buffer

	cmd := child(t, "echo", "arg")
	cmd.Stdin = strings.NewReader("in")
	cmd.Stdout = &stdout
	cmd.Stderr = &stderr

	err := process.Exec{}.Run(t.Context(), cmd)

	var exitErr *process.ExitError
	if !errors.As(err, &exitErr) || exitErr.Code != 3 {
		t.Fatalf("Run() error = %v, want exit status 3", err)
	}

	if got, want := stdout.String(), "out:arg:in"; got != want {
		t.Errorf("stdout = %q, want %q", got, want)
	}

	if got, want := stderr.String(), "err"; got != want {
		t.Errorf("stderr = %q, want %q", got, want)
	}
}

func TestExecKillsChildOnCancel(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithCancel(t.Context())
	started := make(chan struct{})
	pr, pw := io.Pipe()

	go func() {
		var line [8]byte

		_, _ = io.ReadFull(pr, line[:]) // "started\n"
		close(started)
	}()

	cmd := child(t, "block")
	cmd.Stdout = pw

	done := make(chan error, 1)

	go func() { done <- process.Exec{}.Run(ctx, cmd) }()

	<-started
	cancel()

	select {
	case err := <-done:
		if !errors.Is(err, context.Canceled) {
			t.Errorf("Run() error = %v, want context.Canceled", err)
		}
	case <-time.After(30 * time.Second):
		t.Fatal("Run() did not return after cancel")
	}
}

func TestExecStartFailure(t *testing.T) {
	t.Parallel()

	err := process.Exec{}.Run(t.Context(), process.Command{Name: "/nonexistent/child"})

	var exitErr *process.ExitError
	if err == nil || errors.As(err, &exitErr) {
		t.Errorf("Run() error = %v, want a start failure", err)
	}
}

func TestExecSuccess(t *testing.T) {
	t.Parallel()

	err := process.Exec{}.Run(t.Context(), child(t, "ok"))
	if err != nil {
		t.Errorf("Run() error = %v, want nil", err)
	}
}
