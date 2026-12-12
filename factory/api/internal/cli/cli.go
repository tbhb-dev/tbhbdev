// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli wires the API commands to configuration and adapters.
package cli

import (
	"context"
	"io"
	"net/http"
	"os"

	"github.com/spf13/cobra"

	"go.tbhb.dev/tbhbdev/factory/api/internal/adapters/database"
	"go.tbhb.dev/tbhbdev/factory/api/internal/adapters/healthprobe"
	"go.tbhb.dev/tbhbdev/factory/api/internal/adapters/httpin"
	"go.tbhb.dev/tbhbdev/factory/api/internal/sessions"
	"go.tbhb.dev/tbhbdev/factory/config"
	"go.tbhb.dev/tbhbdev/factory/config/load"
	"go.tbhb.dev/tbhbdev/factory/support/command"
	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/output"
	"go.tbhb.dev/tbhbdev/factory/support/telemetry"
)

var version = "dev"

const (
	defaultListen = ":8080"
	listenKey     = "api.listen"
	listenEnv     = "TBHBDEV_API_LISTEN"
	databaseEnv   = "TBHBDEV_API_DATABASE_URL_FILE"
)

// Run executes the API command and returns its shared exit class.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer) errs.ExitClass {
	streams := output.Streams{Stdout: stdout, Stderr: stderr}
	env := make(map[string]string)
	for _, key := range []string{"TBHBDEV_OUTPUT", "AI_AGENT", "CLAUDECODE", "TERM", "NO_COLOR", "XDG_CONFIG_HOME", "XDG_CONFIG_DIRS", listenEnv} {
		if value, found := os.LookupEnv(key); found {
			env[key] = value
		}
	}
	writer, _ := output.Resolve(nil, output.Plain, env, streams)

	var address string
	root := command.NewRoot(command.Options{
		Name:    "tbhbdev-api",
		Short:   "Run the factory API",
		Version: "", // Let RunE handle the version flag through the selected writer.
		Load: func(cmd *cobra.Command, explicit []output.Mode) error {
			resolved, err := output.Resolve(explicit, output.Plain, env, streams)
			writer = resolved
			if err != nil {
				return &errs.Error{Code: "output", Cause: err}
			}

			listen := cmd.Flags().Lookup("listen")
			if listen == nil {
				return nil
			}

			registry, err := config.Default().Extend(config.Module{
				Keys: []config.Key{{Name: listenKey, Kind: config.KindString, Default: defaultListen, Min: 1}},
				Env:  []config.Binding{{Key: listenKey, Env: listenEnv, Flag: "listen"}},
			})
			if err != nil {
				return &errs.Error{Code: "config", Cause: err}
			}
			flags := make(map[string]any)
			if listen.Changed {
				flags[listen.Name] = listen.Value.String()
			}
			home, _ := os.UserHomeDir()
			settings, err := load.Read(load.Options{Registry: &registry, Env: env, Flags: flags, Home: home})
			if err != nil {
				return &errs.Error{Code: "config", Cause: err}
			}
			value, _ := settings.Get(listenKey)
			address = value.Value.(string)

			return nil
		},
	})
	writeVersion := func(text string) error {
		return writer.Result(text, map[string]string{"version": version})
	}
	root.Args = noArguments
	root.RunE = func(cmd *cobra.Command, _ []string) error {
		if cmd.Flags().Lookup("version").Value.String() == "true" {
			return writeVersion(cmd.Name() + " version " + version)
		}
		return &errs.Error{
			Code:      "usage",
			Message:   "a command is required",
			Hint:      "Run tbhbdev-api --help.",
			ExitClass: errs.ExitFailure,
		}
	}
	root.SetFlagErrorFunc(usageError)
	root.SetArgs(args)
	root.SetOut(stdout)
	root.SetErr(stderr)

	serve := &cobra.Command{
		Use: "serve", Short: "Serve the API until interrupted", Args: noArguments,
		RunE: func(cmd *cobra.Command, _ []string) error {
			settings, err := telemetry.Resolve(telemetry.Options{})
			if err != nil {
				_ = writer.Progress("warning: " + err.Error())
			} else if settings.Endpoint != "" && !settings.Allowed {
				_ = writer.Progress("warning: telemetry endpoint is outside the allowlist")
			}

			path := os.Getenv(databaseEnv)
			if path == "" {
				return &errs.Error{
					Code:    "config",
					Message: "the database URL file is required",
					Hint:    "Set " + databaseEnv + " to the file that holds DATABASE_URL.",
				}
			}
			db, err := database.OpenFile(path)
			if err != nil {
				return &errs.Error{Code: "config", Cause: err, Hint: "Check the file named by " + databaseEnv + "."}
			}
			defer db.Close()

			mux := http.NewServeMux()
			if err := sessions.Register(mux, db.DB); err != nil {
				return &errs.Error{Code: "config", Cause: err}
			}
			return httpin.Serve(
				cmd.Context(), address, version,
				os.Getenv("TBHBDEV_API_ENVIRONMENT"), os.Getenv("TBHBDEV_API_CALLERS"), db, mux,
			)
		},
	}
	healthcheck := &cobra.Command{
		Use: "healthcheck", Short: "Probe the API's liveness endpoint", Args: noArguments,
		RunE: func(cmd *cobra.Command, _ []string) error {
			return healthprobe.Check(cmd.Context(), address)
		},
	}
	for _, cmd := range []*cobra.Command{serve, healthcheck} {
		cmd.Flags().String("listen", defaultListen, "API listen address")
	}
	root.AddCommand(serve, healthcheck, &cobra.Command{
		Use: "version", Short: "Print the build version", Args: noArguments,
		RunE: func(*cobra.Command, []string) error {
			return writeVersion(version)
		},
	})

	err := root.ExecuteContext(ctx)
	if diagnosticErr := writer.Diagnostic(err); diagnosticErr != nil {
		return errs.ExitFailure
	}
	return errs.ExitCode(err)
}

func noArguments(cmd *cobra.Command, args []string) error {
	if err := cobra.NoArgs(cmd, args); err != nil {
		return usageError(cmd, err)
	}
	return nil
}

func usageError(cmd *cobra.Command, err error) error {
	return &errs.Error{Code: "usage", Cause: err, Hint: "Run " + cmd.CommandPath() + " --help."}
}
