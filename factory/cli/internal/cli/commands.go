// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"

	"github.com/spf13/cobra"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/pendingstore"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/guard"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/memory"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/report"
)

const evaluationCommand = "evaluation"

// Commands returns the commands that run before the Cobra root parses arguments.
func Commands() map[string]Command {
	return map[string]Command{
		evaluationCommand: runEvaluation,
		"guard":           runGuard,
		"memory":          runMemory,
		"report":          runReport,
	}
}

func runReport(ctx context.Context, command CommandInvocation) int {
	const evidenceFiles = 2

	inv := command.Invocation
	cmd := new(cobra.Command)
	cmd.Use = "report EXTRACT EVENTS"
	cmd.Short = "Compare loop and workflow evidence from local files"
	cmd.Args = cobra.ExactArgs(evidenceFiles)
	cmd.SilenceErrors = true
	cmd.SilenceUsage = true
	cmd.SetArgs(inv.Args)
	cmd.SetOut(inv.Stdout)
	cmd.SetErr(inv.Stderr)
	cmd.RunE = func(cmd *cobra.Command, args []string) error {
		rawExtract, err := os.ReadFile(filepath.Clean(args[0]))
		if err != nil {
			return fmt.Errorf("read extract: %w", err)
		}

		extract, err := report.DecodeExtract(rawExtract)
		if err != nil {
			return fmt.Errorf("load report extract: %w", err)
		}

		rawEvents, err := os.ReadFile(filepath.Clean(args[1]))
		if err != nil {
			return fmt.Errorf("read events: %w", err)
		}

		events, err := report.DecodeEvents(rawEvents)
		if err != nil {
			return fmt.Errorf("load report events: %w", err)
		}

		err = json.NewEncoder(cmd.OutOrStdout()).Encode(report.Compare(extract, events))
		if err != nil {
			return fmt.Errorf("write report: %w", err)
		}

		return nil
	}

	return writeResult(inv.Stderr, cmd.ExecuteContext(ctx))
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

	dir, err := pendingstore.Dir()
	if err != nil {
		return writeResult(inv.Stderr, err)
	}

	err = memory.Run(inv.Args, inv.Stdin, inv.Stdout, pendingstore.Store(dir))
	if err != nil {
		return writeResult(inv.Stderr, err)
	}

	return exitOK
}
