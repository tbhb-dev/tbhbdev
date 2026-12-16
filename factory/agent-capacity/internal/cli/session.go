// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"context"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"strings"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/session"
)

const argumentExit = 2

func sourceSessionFlags(name string, logger *slog.Logger) (*flag.FlagSet, *session.Options) {
	flags := flag.NewFlagSet(name, flag.ContinueOnError)
	flags.SetOutput(io.Discard)

	options := new(session.Options)
	flags.StringVar(&options.Vendor, "vendor", "", "vendor")
	sourceFlagVar(flags, &options.Account, "source", "", "approved capacity source alias", logger)
	flags.StringVar(&options.AliasFile, "alias-file", "", "approved alias file")
	flags.StringVar(&options.Root, "alias-root", "", "parent of alias directories")
	flags.StringVar(&options.Binary, "binary", "", "vendor binary path")

	return flags, options
}

func sessionFlags(name string, logger *slog.Logger) (*flag.FlagSet, *session.Options) {
	flags, options := sourceSessionFlags(name, logger)
	flags.StringVar(&options.Exporter, "exporter", "", "agent-capacity binary path for the status line")
	flags.StringVar(&options.SpoolDir, "spool-dir", "", "snapshot directory")

	return flags, options
}

// setPath gives the vendor process the PATH setting. It reports false if the settings can't be read.
func setPath(options *session.Options) bool {
	values, err := readSettings(os.LookupEnv, nil)
	options.Path = values.path

	return err == nil
}

func loginCommand(ctx context.Context, args []string, input *os.File, output, diagnostic io.Writer) int {
	flags, options := sourceSessionFlags("login", slog.New(slog.NewJSONHandler(diagnostic, nil)))
	if flags.Parse(args) != nil || flags.NArg() != 0 {
		fmt.Fprintln(diagnostic, "login refused")

		return argumentExit
	}

	if !setPath(options) {
		fmt.Fprintln(diagnostic, "login refused")

		return argumentExit
	}

	return session.Login(ctx, *options, input, output, diagnostic)
}

func renderSettings(args []string, output io.Writer, logger *slog.Logger) int {
	flags, options := sessionFlags("render-settings", logger)
	if flags.Parse(args) != nil || flags.NArg() != 0 {
		return argumentExit
	}

	data, err := session.RenderSettings(options.Vendor, options.Account, options.Exporter, options.SpoolDir)
	if err != nil {
		return argumentExit
	}

	_, err = output.Write(data)
	if err != nil {
		return 1
	}

	return 0
}

func sessionCommand(ctx context.Context, args []string, output io.Writer, logger *slog.Logger) int {
	if len(args) == 0 {
		return argumentExit
	}

	if args[0] == "render-settings" {
		return renderSettings(args[1:], output, logger)
	}

	if args[0] != "run" {
		return argumentExit
	}

	flags, options := sessionFlags("run", logger)
	instance := flags.String("instance", "", "vendor and approved alias")
	flags.StringVar(&options.Prompt, "prompt", "ping", "one word scheduling prompt")

	if flags.Parse(args[1:]) != nil || flags.NArg() != 0 {
		return argumentExit
	}

	vendor, source, ok := strings.Cut(*instance, "-")
	if options.Vendor != "" || options.Account != "" ||
		// gomutants:disable-next-line EXPRESSION_REMOVE reason="A missing separator leaves the source empty."
		!ok {
		return argumentExit
	}

	options.Vendor, options.Account = vendor, source
	if !options.Valid() || !setPath(options) {
		return argumentExit
	}

	return (session.Runner{Options: *options, Clock: nil}).Run(session.WithLogger(ctx, logger))
}
