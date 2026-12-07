// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package baddep is a boundary fixture that imports a forbidden package in domain.
package baddep

import (
	"context"
	"os/exec"
)

// Run returns a command to exercise the forbidden os/exec import.
func Run(ctx context.Context) *exec.Cmd {
	return exec.CommandContext(ctx, "true")
}
