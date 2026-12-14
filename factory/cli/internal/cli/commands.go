// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"fmt"
	"os"
	"path/filepath"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/guard"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/memory"
)


// Commands returns the commands that run before the Cobra root parses arguments.
func Commands() map[string]Command {
	return map[string]Command{"guard": runGuard, "memory": runMemory}
}

// runGuard runs a hook guard. A hook payload is read from stdin and the reply written to stdout.
func runGuard(_ context.Context, command CommandInvocation) int {
	inv := command.Invocation

	err := guard.Run(inv.Args, inv.Stdin, inv.Stdout)
	if err != nil {
		return writeResult(inv.Stderr, err)
	}

	return exitOK
}

// runMemory runs a memory command. A note is read from stdin and the record's ID written to stdout.
func runMemory(_ context.Context, command CommandInvocation) int {
	inv := command.Invocation

	dir, err := pendingDir()
	if err != nil {
		return writeResult(inv.Stderr, err)
	}

	err = memory.Run(inv.Args, inv.Stdin, inv.Stdout, dir)
	if err != nil {
		return writeResult(inv.Stderr, err)
	}

	return exitOK
}

// pendingDir returns the folder that holds pending memory records, inside the user's home.
func pendingDir() (string, error) {
	home, err := os.UserHomeDir()
	if err != nil {
		return "", fmt.Errorf("find pending memory folder: %w", err)
	}

	return filepath.Join(home, ".tbhbdev", "memory", "pending"), nil
}
