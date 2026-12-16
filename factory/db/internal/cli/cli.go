// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli binds the migrate, check and version leaves to the process: it builds the shared command root,
// reads the environment, and maps errors to exit codes.
package cli

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/url"
	"os"
	"path/filepath"
	"strings"

	"github.com/spf13/cobra"
	"go.tbhb.dev/tbhbdev/factory/support/command"
	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/output"

	"go.tbhb.dev/tbhbdev/factory/db/internal/schema"
)

const (
	exitFailure = 1
	exitUsage   = 2

	databaseURLEnv        = "DATABASE_URL"
	appDatabaseURLFileEnv = "APP_DATABASE_URL_FILE"
	owner                 = "factory_owner"
	appRole               = "factory_app"
	pgBouncerPort         = "6432"
	tailnetSuffix         = ".ts.net"
)

// version is "dev" unless a release build stamps it as "<version>+<commit>".
var version = "dev"

var (
	errUsage         = errors.New("usage: tbhbdev-db migrate up|check|version")
	errNoURL         = errors.New(databaseURLEnv + " is not set")
	errNotOwner      = errors.New(databaseURLEnv + " must name the " + owner + " user")
	errViaBouncer    = errors.New(databaseURLEnv + " must name Postgres directly, not PgBouncer")
	errInvalidURL    = errors.New(databaseURLEnv + " is not a Postgres URL")
	errNoAppURLFile  = errors.New(appDatabaseURLFileEnv + " is not set")
	errInvalidAppURL = errors.New(appDatabaseURLFileEnv + " is not a Postgres URL")
	errNotAppRole    = errors.New(appDatabaseURLFileEnv + " must name the " + appRole + " user")
)

// Run runs the leaf named by args[0] and returns the process exit code.
func Run(ctx context.Context, args []string, stdout, stderr io.Writer, getenv func(string) string) int {
	streams := output.Streams{Stdout: stdout, Stderr: stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}
	env := outputEnv(getenv)

	writer, err := output.Resolve(nil, output.Plain, env, streams)
	if err != nil {
		return report(writer, err, exitFailure)
	}

	root := command.NewRoot(command.Options{
		Load: func(_ *cobra.Command, explicit []output.Mode) error {
			resolved, resolveErr := output.Resolve(explicit, output.Plain, env, streams)
			if resolveErr != nil {
				return fmt.Errorf("select output: %w", resolveErr)
			}

			writer = resolved

			return nil
		},
		Name:    "tbhbdev-db",
		Short:   "Migrate and check the factory database",
		Version: version,
	})
	root.Args = func(_ *cobra.Command, args []string) error {
		if len(args) > 0 {
			return fmt.Errorf("unknown leaf %q: %w", args[0], errUsage)
		}

		return nil
	}
	root.RunE = func(*cobra.Command, []string) error { return errUsage }
	root.SetFlagErrorFunc(func(_ *cobra.Command, err error) error { return &errs.FlagError{Err: err} })
	root.SetArgs(args)
	root.SetOut(stdout)
	root.SetErr(stderr)

	migrate := &cobra.Command{Use: "migrate", Short: "Change the schema", Args: cobra.NoArgs}
	migrate.AddCommand(upCommand(ctx, getenv, &writer))
	root.AddCommand(migrate, checkCommand(ctx, getenv, &writer), versionCommand(&writer))

	err = root.ExecuteContext(ctx)
	if err == nil {
		return 0
	}

	code := errs.ExitCode(err).Int()
	if errors.Is(err, errUsage) {
		code = exitUsage
	}

	return report(writer, err, code)
}

// report writes err as a diagnostic and returns code, or the failure code when the diagnostic cannot be written.
func report(writer output.Writer, err error, code int) int {
	diagnosticErr := writer.Diagnostic(fmt.Errorf("tbhbdev-db: %w", err))
	if diagnosticErr != nil {
		return exitFailure
	}

	return code
}

// outputEnv returns the environment values that select the output mode.
func outputEnv(getenv func(string) string) map[string]string {
	env := make(map[string]string)

	for _, key := range []string{"TBHBDEV_OUTPUT", "AI_AGENT", "CLAUDECODE", "TERM", "NO_COLOR"} {
		env[key] = getenv(key)
	}

	return env
}

// databaseURL returns DATABASE_URL when it names the owner user and Postgres directly.
func databaseURL(getenv func(string) string) (string, error) {
	raw := getenv(databaseURLEnv)
	if raw == "" {
		return "", errNoURL
	}

	parsed, err := url.Parse(raw)
	if err != nil || (parsed.Scheme != "postgres" && parsed.Scheme != "postgresql") {
		return "", errInvalidURL
	}

	if parsed.User.Username() != owner {
		return "", errNotOwner
	}

	// The private Postgres service on the tailnet forwards its port 5432 to PgBouncer, so a tailnet name is pooled
	// whatever its port.
	if parsed.Port() == pgBouncerPort || strings.HasSuffix(strings.ToLower(parsed.Hostname()), tailnetSuffix) {
		return "", errViaBouncer
	}

	return raw, nil
}

// appDatabaseURL reads APP_DATABASE_URL_FILE and validates that it holds a Postgres URL for factory_app.
func appDatabaseURL(getenv func(string) string) (string, error) {
	path := getenv(appDatabaseURLFileEnv)
	if path == "" {
		return "", errNoAppURLFile
	}

	clean := filepath.Clean(path)

	root, err := os.OpenRoot(filepath.Dir(clean))
	if err != nil {
		return "", fmt.Errorf("read %s: %w", appDatabaseURLFileEnv, err)
	}

	data, readErr := root.ReadFile(filepath.Base(clean))
	closeErr := root.Close()

	err = errors.Join(readErr, closeErr)
	if err != nil {
		return "", fmt.Errorf("read %s: %w", appDatabaseURLFileEnv, err)
	}

	raw := strings.TrimSpace(string(data))

	parsed, err := url.Parse(raw)
	if err != nil || (parsed.Scheme != "postgres" && parsed.Scheme != "postgresql") {
		return "", errInvalidAppURL
	}

	if parsed.User.Username() != appRole {
		return "", errNotAppRole
	}

	return raw, nil
}

// upCommand returns the migrate up leaf: it applies every migration the database lacks, once.
func upCommand(ctx context.Context, getenv func(string) string, writer *output.Writer) *cobra.Command {
	leaf := new(cobra.Command)
	leaf.Use = "up"
	leaf.Short = "Apply the embedded migrations"
	leaf.Args = cobra.NoArgs
	leaf.RunE = func(*cobra.Command, []string) error {
		raw, err := databaseURL(getenv)
		if err != nil {
			return err
		}

		err = schema.Up(ctx, raw)
		if err != nil {
			return fmt.Errorf("migrate up: %w", err)
		}

		return writer.Result("migrated", map[string]string{"result": "migrated"})
	}

	return leaf
}

// checkCommand returns the check leaf: it fails unless the schema is at the embedded latest version.
func checkCommand(ctx context.Context, getenv func(string) string, writer *output.Writer) *cobra.Command {
	leaf := new(cobra.Command)
	leaf.Use = "check"
	leaf.Short = "Report the schema version and fail if it is out of date or dirty"
	leaf.Args = cobra.NoArgs
	leaf.RunE = func(*cobra.Command, []string) error {
		raw, err := databaseURL(getenv)
		if err != nil {
			return err
		}

		appURL, err := appDatabaseURL(getenv)
		if err != nil {
			return err
		}

		state, err := schema.Status(raw)
		if err != nil {
			return fmt.Errorf("check: %w", err)
		}

		err = state.Check()
		if err != nil {
			return fmt.Errorf("check: %w", err)
		}

		appState, err := schema.AppStatus(ctx, appURL)
		if err != nil {
			return fmt.Errorf("check: %w", err)
		}

		err = appState.Check()
		if err != nil {
			return fmt.Errorf("check: %w", err)
		}

		return writer.Result(
			fmt.Sprintf("current (schema version %d)", state.Version),
			map[string]any{
				"result":                  "current",
				"database_schema_version": state.Version,
				"schema_version":          1,
			},
		)
	}

	return leaf
}

// versionCommand returns the version leaf. It writes through the writer the root selects before the leaf runs.
func versionCommand(writer *output.Writer) *cobra.Command {
	leaf := new(cobra.Command)
	leaf.Use = "version"
	leaf.Short = "Print the build version"
	leaf.Args = cobra.NoArgs
	leaf.RunE = func(*cobra.Command, []string) error {
		return writer.Result(version, map[string]string{"version": version})
	}

	return leaf
}
