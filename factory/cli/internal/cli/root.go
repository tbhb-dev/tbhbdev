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
)

const (
	exitOK          = 0
	exitFailure     = 1
	exitInterrupted = 2
	usage           = "Usage: tbhbdev-next [--help] [--version [--json]]\n"
)

// version is "dev" unless a release build stamps it with the release version.
var version = "dev"

var errUnexpectedArgument = errors.New("unexpected argument")

// Run executes the root command using the caller's context and streams.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer) int {
	flags := flag.NewFlagSet("tbhbdev-next", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	showHelp := flags.Bool("help", false, "print root help")
	flags.BoolVar(showHelp, "h", false, "print root help")
	showVersion := flags.Bool("version", false, "print the version")
	flags.BoolVar(showVersion, "V", false, "print the version")
	jsonOutput := flags.Bool("json", false, "write JSON output")
	parseErr := flags.Parse(args)

	var err error

	ctxErr := ctx.Err()
	switch {
	case ctxErr != nil:
		err = ctxErr
	case parseErr != nil:
		err = parseErr
	case flags.NArg() != 0:
		err = fmt.Errorf("%w %q", errUnexpectedArgument, flags.Arg(0))
	case *showHelp || !*showVersion:
		_, err = io.WriteString(stdout, usage)
	case *jsonOutput:
		err = json.NewEncoder(stdout).Encode(map[string]any{"schema_version": 1, "version": version, "commit": ""})
	default:
		_, err = io.WriteString(stdout, "tbhbdev-next "+version+"\n")
	}

	if err == nil {
		return exitOK
	}

	_, writeErr := fmt.Fprintln(stderr, err)
	if errors.Is(errors.Join(err, writeErr), context.Canceled) {
		return exitInterrupted
	}

	return exitFailure
}
