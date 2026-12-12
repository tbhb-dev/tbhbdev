// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
)

var _ error = (*exec.ExitError)(nil)

// Delegate returns a command that runs the helper binary named helper, from the directory of this executable, with
// the name of the command and the arguments that follow it. A command that links heavy packages lives in a helper, so
// the root binary keeps its startup budget.
func Delegate(name, helper string) Command {
	return func(ctx context.Context, command CommandInvocation) int {
		inv := command.Invocation

		self, err := os.Executable()
		if err != nil {
			return writeResult(inv.Stderr, fmt.Errorf("find the executable: %w", err))
		}

		// #nosec G204 -- The helper name is fixed by the caller and sits beside this executable.
		child := exec.CommandContext(
			ctx,
			filepath.Join(filepath.Dir(self), helper),
			append([]string{name}, inv.Args...)...,
		)
		child.Stdin, child.Stdout, child.Stderr = inv.Stdin, inv.Stdout, inv.Stderr

		err = child.Run()
		if exitErr, ok := errors.AsType[*exec.ExitError](err); ok {
			return exitErr.ExitCode()
		}

		if err != nil {
			return writeResult(inv.Stderr, fmt.Errorf("run %s: %w", helper, err))
		}

		return exitOK
	}
}
