// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli assembles and runs the command-line interface.
package cli

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"strings"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/command"
	"go.tbhb.dev/tbhbdev/factory/support/output"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/worktree"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/plan"
)

const (
	exitOK          = 0
	exitFailure     = 1
	exitInterrupted = 2
)

// version is "dev" unless a release build stamps it as "<version>+<commit>".
var version = "dev"

// Invocation holds the arguments and I/O streams for a command run.
type Invocation struct {
	Stdin       io.Reader
	Stdout      io.Writer
	Stderr      io.Writer
	RunLog      string
	RunStampDir string
	Args        []string
}

// CommandInvocation contains the arguments and streams for a dispatched command.
// Worktree holds the checkout paths for work commands.
type CommandInvocation struct {
	Worktree   worktree.Paths
	Invocation Invocation
}

// Command runs a classified subcommand and returns its exit status.
type Command func(ctx context.Context, inv CommandInvocation) int

// Run executes the root command or dispatches a named command using the caller's context and streams.
func Run(ctx context.Context, inv Invocation, commands map[string]Command) int {
	ctxErr := ctx.Err()
	if ctxErr != nil {
		return writeResult(inv.Stderr, ctxErr)
	}

	recordStamp(inv.Args, inv.RunLog, inv.RunStampDir)

	if len(inv.Args) > 0 && commands[inv.Args[0]] != nil {
		return dispatch(ctx, inv, commands)
	}

	return runRoot(ctx, inv)
}

func dispatch(ctx context.Context, inv Invocation, commands map[string]Command) int {
	name := inv.Args[0]

	cmd := commands[name]

	var paths worktree.Paths

	if name != "hook" {
		cwd, err := os.Getwd()
		if err != nil {
			return writeResult(inv.Stderr, err)
		}

		paths, err = worktree.Resolve(cwd)
		if err != nil {
			return writeResult(inv.Stderr, err)
		}
	}

	inv.Args = inv.Args[1:]

	return cmd(ctx, CommandInvocation{Worktree: paths, Invocation: inv})
}

func runRoot(ctx context.Context, inv Invocation) int {
	root := command.NewRoot(command.Options{
		Load:    nil,
		Name:    "tbhbdev-next",
		Short:   "Run the tbhbdev command line",
		Version: version,
	})
	// A root version flag runs before any command and needs no leaves.
	if len(inv.Args) != 1 || (inv.Args[0] != "--version" && inv.Args[0] != "-V") {
		root.AddCommand(versionCommand(inv), planCommand())
	}

	root.SetArgs(inv.Args)
	root.SetIn(inv.Stdin)
	root.SetOut(inv.Stdout)
	root.SetErr(inv.Stderr)

	return writeResult(inv.Stderr, root.ExecuteContext(ctx))
}

// planCommand registers the read-only check of the plan and issue store.
func planCommand() *cobra.Command {
	group := new(cobra.Command)
	group.Use = "plan"
	group.Short = "Inspect plans"

	check := new(cobra.Command)
	check.Use = "check STORE"
	check.Short = "Report missing issue files and open issues without a plan"
	check.Args = cobra.ExactArgs(1)
	check.RunE = func(_ *cobra.Command, args []string) error {
		store, err := os.OpenRoot(args[0])
		if err != nil {
			return fmt.Errorf("open store: %w", err)
		}

		return errors.Join(plan.Check(store.FS()), store.Close())
	}

	group.AddCommand(check)

	return group
}

// versionCommand returns the version group. It reads no configuration, so it works when configuration is broken.
func versionCommand(inv Invocation) *cobra.Command {
	group := new(cobra.Command)
	group.Use = "version"
	group.Short = "Show the build"

	view := new(cobra.Command)
	view.Use = "view"
	view.Short = "Show the version and commit of this build"
	view.Args = cobra.NoArgs
	view.RunE = func(cmd *cobra.Command, _ []string) error {
		return viewVersion(cmd, inv)
	}

	group.AddCommand(view)

	return group
}

func viewVersion(cmd *cobra.Command, inv Invocation) error {
	var explicit []output.Mode

	flags := cmd.Flags()

	for _, name := range []string{"json", "plain"} {
		if flags.Changed(name) {
			explicit = append(explicit, output.Mode(name))
		}
	}

	if flags.Changed("format") {
		format, err := flags.GetString("format")
		if err != nil {
			return fmt.Errorf("read format flag: %w", err)
		}

		explicit = append(explicit, output.Mode(format))
	}

	streams := output.Streams{
		Stdout:    inv.Stdout,
		Stderr:    inv.Stderr,
		StdinTTY:  false,
		StdoutTTY: false,
		StderrTTY: false,
	}

	writer, err := output.Resolve(explicit, output.Plain, nil, streams)
	if err != nil {
		return fmt.Errorf("select output: %w", err)
	}

	ver, rev := buildVersion()

	text := "tbhbdev-next " + ver
	if rev != "" {
		text += "+" + rev
	}

	err = writer.Result(text, map[string]any{"schema_version": 1, "version": ver, "commit": rev})
	if err != nil {
		return fmt.Errorf("write version: %w", err)
	}

	return nil
}

func buildVersion() (string, string) {
	ver, rev, hasCommit := strings.Cut(version, "+")
	if ver == "" {
		ver = "dev"
	}

	if hasCommit && rev != "" {
		return ver, rev
	}

	return ver, ""
}

func writeResult(stderr io.Writer, err error) int {
	if err == nil {
		return exitOK
	}

	_, writeErr := fmt.Fprintln(stderr, err)
	if errors.Is(errors.Join(err, writeErr), context.Canceled) {
		return exitInterrupted
	}

	return exitCode(err)
}
