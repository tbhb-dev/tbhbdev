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

// version is "dev" unless a release build stamps it as "<version>+<commit>".
var version = "dev"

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

// Observer runs one named command and returns its exit status.
type Observer func(ctx context.Context, name string, run func(context.Context) int) int

// Instrument routes every command through the observer. The arguments and
// streams reach the command as before, and the observer sees only its name.
func Instrument(commands map[string]Command, observe Observer) map[string]Command {
	wrapped := make(map[string]Command, len(commands))

	for name, cmd := range commands {
		wrapped[name] = func(ctx context.Context, inv CommandInvocation) int {
			return observe(ctx, name, func(ctx context.Context) int { return cmd(ctx, inv) })
		}
	}

	return wrapped
}

// Run executes the root command or dispatches a named command using the caller's context and streams.
func Run(ctx context.Context, inv Invocation, commands map[string]Command) int {
	ctxErr := ctx.Err()
	if ctxErr != nil {
		return writeResult(inv.Stderr, ctxErr)
	}

	recordStamp(inv.Args, inv.RunLog, inv.RunStampDir)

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

	ver, rev := buildVersion()

	if *jsonOutput {
		err := json.NewEncoder(stdout).Encode(map[string]any{"schema_version": 1, "version": ver, "commit": rev})

		return writeResult(stderr, err)
	}

	_, err := io.WriteString(stdout, "tbhbdev-next "+ver+"\n")

	return writeResult(stderr, err)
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

	return exitFailure
}
