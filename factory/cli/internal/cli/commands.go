// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"errors"
	"fmt"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/guard"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/hookio"
)

// errGuardUsage marks a guard invocation the command does not know.
var errGuardUsage = errors.New("usage: tbhbdev-next guard memory <claude|codex|antigravity>")

// Commands returns the commands that run before the Cobra root parses arguments.
func Commands() map[string]Command {
	return map[string]Command{"guard": runGuard}
}

// runGuard runs a hook guard. A hook payload is read from stdin and the reply written to stdout.
func runGuard(_ context.Context, command CommandInvocation) int {
	inv := command.Invocation

	harness, err := parseGuardArgs(inv.Args)
	if err != nil {
		return writeResult(inv.Stderr, err)
	}

	err = guard.Memory(harness, inv.Stdin, inv.Stdout)
	if err != nil {
		return writeResult(inv.Stderr, err)
	}

	return exitOK
}

func parseGuardArgs(args []string) (hookio.Harness, error) {
	if len(args) != 2 || args[0] != "memory" {
		return hookio.Claude, errGuardUsage
	}

	switch args[1] {
	case "claude":
		return hookio.Claude, nil
	case "codex":
		return hookio.Codex, nil
	case "antigravity":
		return hookio.Antigravity, nil
	default:
		return hookio.Claude, fmt.Errorf("%w: unknown harness %q", errGuardUsage, args[1])
	}
}
