// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command tbhbdev-next-e2e links test commands through the production CLI dispatch.
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"os/signal"
	"strings"
	"syscall"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/telemetry"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

const (
	exitOK      = 0
	exitFailure = 1
	exitDeny    = 2
)

type hookResponse struct {
	Decision string   `json:"decision"`
	Args     []string `json:"args"`
}

func fail(stderr io.Writer, err error) int {
	_, writeErr := fmt.Fprintln(stderr, err)
	if writeErr != nil {
		return exitFailure
	}

	return exitFailure
}

func runHook(_ context.Context, command cli.CommandInvocation) int {
	inv := command.Invocation

	data, err := io.ReadAll(inv.Stdin)
	if err != nil {
		return fail(inv.Stderr, err)
	}

	decision := strings.TrimSpace(string(data))

	var status int

	switch decision {
	case "allow":
		status = exitOK
	case "deny":
		status = exitDeny
	default:
		_, writeErr := fmt.Fprintf(inv.Stderr, "unexpected hook input %q\n", decision)
		if writeErr != nil {
			return exitFailure
		}

		return exitFailure
	}

	encErr := json.NewEncoder(inv.Stdout).Encode(hookResponse{
		Decision: decision,
		Args:     inv.Args,
	})
	if encErr != nil {
		return fail(inv.Stderr, encErr)
	}

	return status
}

func main() {
	ctx, stop := signal.NotifyContext(telemetry.ParentFromEnv(context.Background(), nil), os.Interrupt, syscall.SIGTERM)
	code := cli.Run(ctx, cli.Invocation{
		Args:        os.Args[1:],
		Stdin:       os.Stdin,
		Stdout:      os.Stdout,
		Stderr:      os.Stderr,
		RunLog:      os.Getenv("TBHBDEV_RUN_LOG"),
		RunStampDir: os.Getenv("TBHBDEV_RUN_STAMP_DIR"),
	}, cli.Instrument(map[string]cli.Command{
		"hook": runHook,
		"work": func(_ context.Context, command cli.CommandInvocation) int {
			paths := command.Worktree
			inv := command.Invocation

			_, err := fmt.Fprintf(inv.Stdout, "root=%s\ngit=%s\ncommon=%s\n", paths.Root, paths.GitDir, paths.CommonDir)
			if err != nil {
				return fail(inv.Stderr, err)
			}

			return exitOK
		},
	}, telemetry.NewExporter().Observe))

	stop()
	os.Exit(code)
}
