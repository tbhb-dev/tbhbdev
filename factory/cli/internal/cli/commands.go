// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/guard"
)

// Commands returns the commands that run before the Cobra root parses arguments.
func Commands() map[string]Command {
	return map[string]Command{"guard": runGuard}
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
