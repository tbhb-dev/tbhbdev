// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package cli runs the agent-capacity commands for the process entry point.
package cli

import (
	"context"
	"errors"
	"flag"
	"io"
	"log/slog"
	"os"
	"strings"
	"sync"
	"time"

	"go.opentelemetry.io/contrib/bridges/otelslog"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/log"
	"go.opentelemetry.io/otel/metric"
	"go.tbhb.dev/tbhbdev/factory/support/output"
	"go.tbhb.dev/tbhbdev/factory/support/telemetry"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/export"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/source/agy"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/source/claude"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/source/codex"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/spool"
)

// Provider supplies a meter and flushes on shutdown.
type Provider interface {
	metric.MeterProvider
	Shutdown(ctx context.Context) error
}

// Runtime keeps source registration and SDK creation at the command boundary.
type Runtime struct {
	NewRegistry func(string, string) (capacity.Registry, error)
	NewProvider func(context.Context) (Provider, error)
	Registry    func(string) capacity.Registry
	Usage       func(context.Context) ([]byte, error)
	ClaudeUsage func(context.Context) ([]byte, error)
}

// Run executes the command line and returns the process exit status.
func Run(ctx context.Context, args []string) int {
	return run(ctx, args, os.Stderr)
}

func run(ctx context.Context, args []string, stderr io.Writer) int {
	logger := slog.New(slog.NewJSONHandler(stderr, nil))

	// Export failures stay on local stderr. The logger below may feed the log exporter, so reporting through it would
	// export each failure again.
	otel.SetErrorHandler(exportErrorHandler(ctx, logger))

	var base settings

	// Only the long-running collector and session runner export logs. The commands that hooks start stay quick and
	// local, and so they don't check the export settings.
	if exportsLogs(args) {
		var err error

		base, err = readSettings(os.LookupEnv, nil)
		if err != nil {
			logger.ErrorContext(ctx, "invalid settings", "reason", err.Error())

			return 1
		}

		base = base.withSharedEndpoint(sharedTelemetryEndpoint())

		var flush func()

		logger, flush = exportLogs(ctx, logger, base.logs)
		defer flush()
	}

	runtime := newRuntime(logger, base.metrics)

	return runtime.Run(ctx, args, os.Stdout, logger)
}

func exportsLogs(args []string) bool {
	if len(args) == 0 {
		return false
	}

	if args[0] == "serve" || len(args) > 1 && args[0] == "session" && args[1] == "run" {
		return true
	}

	if args[0] == "probe" {
		opts, err := parseProbe(args[1:], nil)

		return err == nil && opts.interval > 0
	}

	return false
}

// exportLogs tees the logger into an OpenTelemetry log provider. If setup fails, it keeps the stderr logger.
// The returned function flushes the provider.
func exportLogs(ctx context.Context, stderr *slog.Logger, options export.Options) (*slog.Logger, func()) {
	logs, err := export.NewLogProvider(ctx, options)
	if err != nil {
		stderr.ErrorContext(ctx, "log setup failed", "class", capacity.ErrorClass(err))

		return stderr, func() {}
	}

	return collectorLogger(os.Stderr, logs), func() {
		shutdownCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), shutdownTimeout)
		defer cancel()

		shutdownErr := logs.Shutdown(shutdownCtx)
		if shutdownErr != nil {
			stderr.ErrorContext(ctx, "log shutdown failed", "class", capacity.ErrorClass(shutdownErr))
		}
	}
}

func sharedTelemetryEndpoint() string {
	var options telemetry.Options

	settings, err := telemetry.Resolve(options)
	if err != nil || !settings.Allowed {
		return ""
	}

	return settings.Endpoint
}

// collectorLogger writes JSON lines to stderr and sends each record to the OpenTelemetry log provider.
func collectorLogger(stderr io.Writer, provider log.LoggerProvider) *slog.Logger {
	return slog.New(slog.NewMultiHandler(
		slog.NewJSONHandler(stderr, nil),
		otelslog.NewHandler(logScope, otelslog.WithLoggerProvider(provider)),
	))
}

// maxExportErrors bounds the distinct export errors remembered, so errors with changing text cannot grow the set.
const maxExportErrors = 64

// exportErrorHandler logs each distinct export error once. Pass a logger that does not feed the OpenTelemetry log
// provider, or a failing log export would log an error that is exported, and fails, again every interval.
func exportErrorHandler(ctx context.Context, logger *slog.Logger) otel.ErrorHandlerFunc {
	var (
		mutex sync.Mutex
		seen  = map[string]struct{}{}
	)

	return func(err error) {
		text := err.Error()

		mutex.Lock()

		_, repeated := seen[text]
		if len(seen) >= maxExportErrors {
			clear(seen)
		}

		seen[text] = struct{}{}

		mutex.Unlock()

		if repeated {
			return
		}

		logger.ErrorContext(ctx, "export failed", "class", exportClass(err))
		logger.DebugContext(ctx, "export error text", "error", text)
	}
}

// exportClass names the cause of an export error. An error that is not a transport or deadline failure came from
// the endpoint's response or the request it rejected, so it is not reported as a read failure.
func exportClass(err error) string {
	class := capacity.ErrorClass(err)
	if class == "read" {
		return "rejected"
	}

	return class
}

func newRuntime(logger *slog.Logger, metrics export.Options) Runtime {
	return Runtime{
		NewRegistry: func(home, account string) (capacity.Registry, error) {
			return codex.Register(home, account, logger)
		},
		Registry: func(dir string) capacity.Registry {
			return capacity.Registry{
				{Name: capacity.ClaudeStatusline, Source: claude.Source{Dir: dir, Logger: logger}},
				{Name: capacity.AGYStatusline, Source: agy.Source{Dir: dir, Logger: logger}},
				{Name: capacity.CodexProbe, Source: codex.SpoolSource{Dir: dir, Logger: logger}},
			}
		},
		NewProvider: func(ctx context.Context) (Provider, error) { return export.NewProvider(ctx, metrics) },
		Usage:       runUsage,
		ClaudeUsage: runClaudeUsage,
	}
}

const (
	shutdownTimeout = 5 * time.Second
	logScope        = "github.com/tbhb-dev/tbhbdev/factory/agent-capacity"
)

var errArguments = errors.New("invalid arguments")

// Run executes serve or another subcommand. Errors log fixed messages and safe classes.
func (r Runtime) Run(ctx context.Context, args []string, out io.Writer, logger *slog.Logger) int {
	if code, handled := runSessionCommand(ctx, args, out, logger); handled {
		return code
	}

	command := r.subcommand(ctx, args, out, logger)
	if command != nil {
		return command()
	}

	options, err := parseServe(args, logger)
	if err != nil {
		logger.ErrorContext(ctx, "invalid command", "class", "arguments")

		return 1
	}

	if options.spoolDir == "" {
		logger.ErrorContext(ctx, spool.ErrDirectory.Error(), "class", "arguments")

		return 1
	}

	registry := r.Registry(options.spoolDir)
	if r.NewRegistry != nil {
		codexRegistry, registryErr := r.NewRegistry(options.codexHome, options.codexSource)
		if registryErr != nil {
			logger.ErrorContext(ctx, "invalid command", "class", "arguments")

			return 1
		}

		codexRegistry.SetKind(options.codexKind)
		registry = append(registry, codexRegistry...)
	}

	transcripts, transcriptErr := claude.RegisterTranscripts(options.claudeTranscripts, options.claudeSource)
	if transcriptErr != nil {
		logger.ErrorContext(ctx, "invalid command", "class", "arguments")

		return 1
	}

	transcripts.SetKind(options.claudeKind)
	registry = append(registry, transcripts...)

	provider, err := r.NewProvider(ctx)
	if err != nil {
		logger.ErrorContext(ctx, "setup failed", "class", capacity.ErrorClass(err))

		return 1
	}

	collector, err := export.New(provider.Meter(logScope), time.Now)
	if err == nil {
		ticker := time.NewTicker(options.interval)
		defer ticker.Stop()

		Serve(ctx, registry, collector, logger, ticker.C, time.Now)
	} else {
		logger.ErrorContext(ctx, "setup failed", "class", capacity.ErrorClass(err))
	}

	shutdownCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), shutdownTimeout)
	defer cancel()

	shutdownErr := provider.Shutdown(shutdownCtx)
	if shutdownErr != nil {
		logger.ErrorContext(ctx, "shutdown failed", "class", capacity.ErrorClass(shutdownErr))
	}

	if errors.Join(err, shutdownErr) != nil {
		return 1
	}

	return 0
}

// runSessionCommand runs the login and session commands. The second result is false for any other arguments.
func runSessionCommand(ctx context.Context, args []string, out io.Writer, logger *slog.Logger) (int, bool) {
	if len(args) == 0 {
		return 0, false
	}

	switch args[0] {
	case "login":
		// gomutants:disable-next-line INTEGER_INCREMENT,INTEGER_DECREMENT reason="Any other slice ends in the same refusal."
		return loginCommand(ctx, args[1:], os.Stdin, out, os.Stderr), true
	case "session":
		return sessionCommand(ctx, args[1:], out, logger), true
	default:
		return 0, false
	}
}

// subcommand returns the command other than serve that the arguments name, or nil for serve.
func (r Runtime) subcommand(ctx context.Context, args []string, out io.Writer, logger *slog.Logger) func() int {
	if len(args) == 1 && args[0] == "version" {
		return func() int { return version(ctx, out, os.Stderr, logger) }
	}

	if len(args) == 0 {
		return nil
	}

	switch args[0] {
	case "statusline":
		return func() int { return statusline(ctx, args[1:], os.Stdin, logger) }
	case "probe":
		return func() int { return r.probe(ctx, args[1:], logger) }
	default:
		return nil
	}
}

// version writes the version as a result in the selected output mode. A failure is a diagnostic on stderr.
func version(ctx context.Context, out, diagnostics io.Writer, logger *slog.Logger) int {
	env := map[string]string{
		"TBHBDEV_OUTPUT": os.Getenv("TBHBDEV_OUTPUT"),
		"AI_AGENT":       os.Getenv("AI_AGENT"),
		"CLAUDECODE":     os.Getenv("CLAUDECODE"),
	}
	streams := output.Streams{Stdout: out, Stderr: diagnostics, StdinTTY: false, StdoutTTY: false, StderrTTY: false}

	writer, err := output.Resolve(nil, output.Plain, env, streams)
	if err == nil {
		err = writer.Result("agent-capacity 0.0.0-dev", map[string]string{"version": "0.0.0-dev"})
	}

	if err == nil {
		return 0
	}

	diagnosticErr := writer.Diagnostic(err)
	if diagnosticErr != nil {
		logger.ErrorContext(ctx, "diagnostic failed", "class", capacity.ErrorClass(diagnosticErr))
	}

	return 1
}

type serveOptions struct {
	claudeTranscripts string
	claudeSource      string
	claudeKind        capacity.Kind
	spoolDir          string
	codexHome         string
	codexSource       string
	codexKind         capacity.Kind
	interval          time.Duration
}

func sourceFlag(flags *flag.FlagSet, name, initial, help string, logger *slog.Logger) *string {
	value := new(string)
	sourceFlagVar(flags, value, name, initial, help, logger)

	return value
}

func sourceFlagVar(flags *flag.FlagSet, value *string, name, initial, help string, logger *slog.Logger) {
	flags.StringVar(value, name, initial, help)
	old := strings.Replace(name, "source", "account", 1)
	flags.Func(old, "deprecated alias for --"+name, func(alias string) error {
		if logger != nil {
			logger.Warn("--" + old + " is deprecated; use --" + name)
		}

		*value = alias

		return nil
	})
}

func kindFlag(flags *flag.FlagSet, name string) *string {
	return flags.String(name, string(capacity.Subscription), "capacity source kind (subscription or api)")
}

func parseServe(args []string, logger *slog.Logger) (serveOptions, error) {
	const claudeKindName = "claude-source-kind"

	if len(args) == 0 || args[0] != "serve" {
		return serveOptions{}, errArguments
	}

	flags := flag.NewFlagSet("serve", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	flags.String(flagCodexHome, "", "Codex rollout home")
	codexSource := sourceFlag(flags, "codex-source", "primary", "Codex capacity source alias", logger)
	codexKind := kindFlag(flags, "codex-source-kind")
	flags.String(flagClaudeTranscripts, "", "transcript files or directories, separated by commas")
	claudeSource := sourceFlag(
		flags,
		"claude-source",
		"primary",
		"Claude capacity source alias or an absolute path to a file holding it",
		logger,
	)
	claudeKind := kindFlag(flags, claudeKindName)
	flags.String(flagSpoolDir, "", "snapshot directory")
	interval := flags.Duration("interval", time.Minute, "source read interval")

	err := flags.Parse(args[1:])
	if err != nil {
		return serveOptions{}, errArguments
	}

	if flags.NArg() != 0 || *interval <= 0 || !capacity.Kind(*codexKind).Valid() ||
		!capacity.Kind(*claudeKind).Valid() {
		return serveOptions{}, errArguments
	}

	// A flag overrides its environment variable.
	values, err := readSettings(os.LookupEnv, flags)
	if err != nil {
		return serveOptions{}, errArguments
	}

	var claudeKindOverride capacity.Kind

	flags.Visit(func(set *flag.Flag) {
		if set.Name == claudeKindName {
			claudeKindOverride = capacity.Kind(*claudeKind)
		}
	})

	return serveOptions{
		interval:          *interval,
		spoolDir:          values.spoolDir,
		codexHome:         values.codexHome,
		codexSource:       *codexSource,
		codexKind:         capacity.Kind(*codexKind),
		claudeTranscripts: values.claudeTranscripts,
		claudeSource:      *claudeSource,
		claudeKind:        claudeKindOverride,
	}, nil
}

// Serve collects immediately and after each tick until the context is canceled.
// Failed sources contribute no readings. Other sources continue to be read.
func Serve(ctx context.Context, registry capacity.Registry, collector *export.Collector,
	logger *slog.Logger, ticks <-chan time.Time, now func() time.Time,
) {
	for {
		readings, failures := registry.Read(ctx, now())
		for _, failure := range failures {
			logger.ErrorContext(ctx, "source read failed", "source", failure.Source, "class", failure.Class)
		}
		// Registry validates each batch. Replace also guards direct callers.
		_ = collector.Replace(readings) //nolint:errcheck // Registry validates every reading before Replace.

		select {
		case <-ctx.Done():
			return
		case <-ticks:
		}
	}
}
