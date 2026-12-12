// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package ssh runs the system ssh through the process runner, so the
// operator's SSH configuration applies to every call.
//
// # Production callers
//
// None.
//
// # Test callers
//
// factory/support/ssh.
//
// # Planned consumers
//
// The Go ports of remote agent and host operations.
package ssh

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os/exec"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/support/process"
)

var _ error = (*exec.ExitError)(nil)

// failed is the status reported when no remote status exists.
const failed = -1

// Runner starts a child process. process.Runner satisfies it.
type Runner interface {
	Run(ctx context.Context, command process.Command) error
}

// Client runs ssh. Its zero value runs the ssh found on PATH directly.
type Client struct {
	// Runner starts ssh. Nil uses process.Runner.
	Runner Runner
	// Path names the ssh program. Empty means "ssh".
	Path string
}

// Request is one ssh call. Nil streams are connected to the null device.
type Request struct {
	Stdin  io.Reader
	Stdout io.Writer
	Stderr io.Writer
	// Destination is the operator's host alias, passed to ssh unchanged.
	Destination string
	// Remote is the remote command, one word per element. Empty opens a login session.
	Remote []string
}

// Run executes the request and returns the exit status of ssh, which is the
// remote command's status. A start failure or a signal returns -1 and an error.
// The remote shell receives each Remote word as one word.
func (c Client) Run(ctx context.Context, request Request) (int, error) {
	runner := c.Runner
	if runner == nil {
		runner = process.Runner{}
	}

	path := c.Path
	if path == "" {
		path = "ssh"
	}

	args := []string{"--", request.Destination}
	if len(request.Remote) > 0 {
		words := make([]string, len(request.Remote))
		for i, word := range request.Remote {
			words[i] = quote(word)
		}

		args = append(args, strings.Join(words, " "))
	}

	err := runner.Run(ctx, process.Command{
		Stdin: request.Stdin, Stdout: request.Stdout, Stderr: request.Stderr,
		Path: path, Args: args, Env: nil,
	})
	if err == nil {
		return 0, nil
	}

	exit, ok := errors.AsType[*exec.ExitError](err)
	if ok && exit.ExitCode() >= 0 {
		return exit.ExitCode(), nil
	}

	return failed, fmt.Errorf("run ssh: %w", err)
}

// quote makes the remote shell read word back as a single word.
func quote(word string) string {
	if word != "" && !strings.ContainsFunc(word, unsafe) {
		return word
	}

	return "'" + strings.ReplaceAll(word, "'", `'\''`) + "'"
}

func unsafe(r rune) bool {
	switch {
	case r >= 'a' && r <= 'z', r >= 'A' && r <= 'Z', r >= '0' && r <= '9':
		return false
	default:
		return !strings.ContainsRune("_@%+=:,./-", r)
	}
}
