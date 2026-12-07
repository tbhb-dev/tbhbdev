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
	"strings"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/telemetry"
)

const (
	exitOK          = 0
	exitFailure     = 1
	exitInterrupted = 2
	version         = "dev"
	usage           = "Usage: tbhbdev-next [--help] [--version [--json]]\n"
)

var (
	errUnexpectedArgument = errors.New("unexpected argument")
	errUnknownCommand     = errors.New("unknown command")
)

// Invocation holds the arguments and I/O streams for a command run.
type Invocation struct {
	Stdin  io.Reader
	Stdout io.Writer
	Stderr io.Writer
	Args   []string
}

// Command runs a classified subcommand and returns its exit status.
type Command func(ctx context.Context, inv Invocation) int

// Run executes the root command or dispatches a named command using the caller's context and streams.
func Run(ctx context.Context, inv Invocation, commands map[string]Command) int {
	name := "root"

	var cmd Command

	dispatch := len(inv.Args) > 0 && !strings.HasPrefix(inv.Args[0], "-")
	if dispatch {
		name = "unknown"
		cmd = commands[inv.Args[0]]

		if cmd != nil {
			name = inv.Args[0]
		}
	}

	return telemetry.ObserveInvocation(ctx, name, func(ctx context.Context) int {
		ctxErr := ctx.Err()

		switch {
		case ctxErr != nil:
			return writeResult(inv.Stderr, ctxErr)
		case cmd != nil:
			inv.Args = inv.Args[1:]

			return cmd(ctx, inv)
		case dispatch:
			return writeResult(inv.Stderr, fmt.Errorf("%w %q", errUnknownCommand, inv.Args[0]))
		default:
			return runRoot(inv.Args, inv.Stdout, inv.Stderr)
		}
	})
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

	if *jsonOutput {
		err := json.NewEncoder(stdout).Encode(map[string]any{"schema_version": 1, "version": version, "commit": ""})

		return writeResult(stderr, err)
	}

	_, err := io.WriteString(stdout, "tbhbdev-next "+version+"\n")

	return writeResult(stderr, err)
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
