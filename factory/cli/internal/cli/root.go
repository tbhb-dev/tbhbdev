// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli assembles and runs the command-line interface.
package cli

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"os"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/worktree"
)

const (
	exitOK          = 0
	exitFailure     = 1
	exitInterrupted = 2
	usage           = "Usage: tbhbdev-next [--help] [--version [--json]]\n"
)

// version carries the version and commit supplied by the release link action.
var version = "TBHB_VERSION=dev;TBHB_COMMIT=unknown;"

var (
	errUnexpectedArgument = errors.New("unexpected argument")
	errUnknownCommand     = errors.New("unknown command")
)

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

	recordStamp(inv)

	if len(inv.Args) > 0 && !strings.HasPrefix(inv.Args[0], "-") {
		return dispatch(ctx, inv, commands)
	}

	return runRoot(inv.Args, inv.Stdout, inv.Stderr)
}

func dispatch(ctx context.Context, inv Invocation, commands map[string]Command) int {
	name := inv.Args[0]

	cmd, ok := commands[name]
	if !ok {
		return writeResult(inv.Stderr, fmt.Errorf("%w %q", errUnknownCommand, name))
	}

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

func runRoot(args []string, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet("tbhbdev-next", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	showHelp := flags.Bool("help", false, "print root help")
	flags.BoolVar(showHelp, "h", false, "print root help")
	showVersion := flags.Bool("version", false, "print the version")
	flags.BoolVar(showVersion, "V", false, "print the version")
	jsonOutput := flags.Bool("json", false, "write JSON output")

	parseErr := flags.Parse(args)
	if parseErr != nil {
		return writeResult(stderr, parseErr)
	}

	if flags.NArg() != 0 {
		return writeResult(stderr, fmt.Errorf("%w %q", errUnexpectedArgument, flags.Arg(0)))
	}

	if *showHelp || !*showVersion {
		_, err := io.WriteString(stdout, usage)

		return writeResult(stderr, err)
	}

	ver, commit := releaseIdentity()
	if *jsonOutput {
		err := json.NewEncoder(stdout).Encode(map[string]any{"schema_version": 1, "version": ver, "commit": commit})

		return writeResult(stderr, err)
	}

	_, err := io.WriteString(stdout, "tbhbdev-next "+ver+"\n")

	return writeResult(stderr, err)
}

func releaseIdentity() (string, string) {
	ver, rest, _ := strings.Cut(version, ";")
	commit := strings.TrimSuffix(rest, ";")

	return strings.TrimPrefix(ver, "TBHB_VERSION="), strings.TrimPrefix(commit, "TBHB_COMMIT=")
}

func writeResult(stderr io.Writer, err error) int {
	if err == nil {
		return exitOK
	}

	_, writeErr := fmt.Fprintln(stderr, err)
	if errors.Is(errors.Join(err, writeErr), context.Canceled) {
		return exitInterrupted
	}

	return exitFailure
}
