// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/metric"
	"go.opentelemetry.io/otel/sdk/metric/metricdata"

	sdkmetric "go.opentelemetry.io/otel/sdk/metric"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/capacity"
	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/export"
)

const (
	freshLabel       = "fresh"
	carriedLabel     = "carried"
	droppedLabel     = "dropped"
	utilizationGauge = "agent.capacity.window.utilization"
	serveCommand     = "serve"
	processTest      = "AGENT_CAPACITY_PROCESS_TEST"
	versionCommand   = "version"
	versionLine      = "agent-capacity 0.0.0-dev\n"
	extraArgument    = "extra"
	invalidCommand   = "invalid command"
	invalidInterval  = "--interval=invalid"
	zeroInterval     = "--interval=0"
	testAccount      = "work_2-a"
	codexSource      = "codex_rollout"
	readClass        = "read"
	invalidClass     = "invalid"
)

func TestMain(tests *testing.M) {
	if os.Getenv(processTest) == "1" {
		os.Exit(Run(context.Background(), os.Args[1:]))
	}

	os.Exit(tests.Run())
}

func TestProcess(t *testing.T) {
	t.Parallel()

	executable, err := os.Executable()
	require.NoError(t, err)

	sink := httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, _ *http.Request) {
		response.WriteHeader(http.StatusOK)
	}))
	t.Cleanup(sink.Close)

	for _, testCase := range []struct {
		output  string
		message string
		args    []string
		code    int
	}{
		{versionLine, "", []string{versionCommand}, 0},
		{"", invalidCommand, nil, 1},
		{"", invalidCommand, []string{serveCommand, invalidInterval}, 1},
	} {
		command := exec.CommandContext(t.Context(), executable, testCase.args...)

		command.Env = append(
			os.Environ(),
			processTest+"=1",
			"OTEL_EXPORTER_OTLP_LOGS_ENDPOINT="+sink.URL,
			"AGENT_CAPACITY_SPOOL_DIR="+t.TempDir(),
		)

		var out, logs bytes.Buffer

		command.Stdout = &out
		command.Stderr = &logs

		runErr := command.Run()
		if testCase.code == 0 {
			require.NoError(t, runErr)
		} else {
			var exitErr *exec.ExitError
			require.ErrorAs(t, runErr, &exitErr)
			assert.Equal(t, testCase.code, exitErr.ExitCode())
		}

		assert.Equal(t, testCase.output, out.String())
		assertLogs(t, &logs, testCase.message)
	}
}

func TestVersionOutput(t *testing.T) {
	// Restore the variable after the last case.
	t.Setenv("TBHBDEV_OUTPUT", "")

	discard := slog.New(slog.DiscardHandler)

	for _, testCase := range []struct {
		mode   string
		stdout string
		stderr string
		code   int
	}{
		{"json", "{\"version\":\"0.0.0-dev\"}\n", "", 0},
		{"plain", versionLine, "", 0},
		{"bogus", "", "TBHBDEV_OUTPUT must be json, plain, or human\n", 1},
	} {
		t.Setenv("TBHBDEV_OUTPUT", testCase.mode)

		var out, diagnostics bytes.Buffer

		assert.Equal(t, testCase.code, version(t.Context(), &out, &diagnostics, discard), testCase.mode)
		assert.Equal(t, testCase.stdout, out.String(), testCase.mode)
		assert.Equal(t, testCase.stderr, diagnostics.String(), testCase.mode)
	}
}

func TestVersionWriteFailure(t *testing.T) {
	t.Setenv("TBHBDEV_OUTPUT", "")

	var diagnostics, logs bytes.Buffer

	logger := slog.New(slog.NewJSONHandler(&logs, nil))

	assert.Equal(t, 1, version(t.Context(), failingWriter{}, &diagnostics, logger))
	assert.Equal(t, "write line: "+errWrite.Error()+"\n", diagnostics.String())
	assertLogs(t, &logs, "")

	assert.Equal(t, 1, version(t.Context(), failingWriter{}, failingWriter{}, logger))
	assertLogs(t, &logs, "diagnostic failed")
}

func TestParseInterval(t *testing.T) {
	t.Parallel()

	for _, testCase := range []struct {
		args []string
		want time.Duration
	}{
		{[]string{serveCommand}, time.Minute},
		{[]string{serveCommand, "--interval=1ns"}, time.Nanosecond},
		{[]string{serveCommand, "--interval=2s"}, 2 * time.Second},
	} {
		got, err := parseServe(testCase.args)
		require.NoError(t, err)
		assert.Equal(t, testCase.want, got.interval)
	}

	for _, args := range [][]string{
		nil,
		{versionCommand},
		{serveCommand, invalidInterval},
		{serveCommand, zeroInterval},
		{serveCommand, "--interval=-1ns"},
		{serveCommand, extraArgument},
		{serveCommand, "--endpoint=unused"},
	} {
		got, err := parseServe(args)
		require.EqualError(t, err, "invalid arguments")
		assert.Zero(t, got)
	}
}

// quietRuntime returns the command runtime with its logs discarded and the default transport.
func quietRuntime(t *testing.T) Runtime {
	t.Helper()

	return newRuntime(t.Context(), slog.New(slog.DiscardHandler), export.Options{Protocol: "", Endpoint: ""})
}

func TestRunReportsProviderSetupFailure(t *testing.T) {
	t.Setenv("OTEL_RESOURCE_ATTRIBUTES", "malformed")

	var logs bytes.Buffer

	logger := slog.New(slog.NewJSONHandler(&logs, nil))
	runtime := newRuntime(t.Context(), logger, export.Options{Protocol: "", Endpoint: ""})
	args := []string{serveCommand, "--spool-dir=" + t.TempDir()}

	assert.Equal(t, 1, runtime.Run(t.Context(), args, io.Discard, logger))
	assertLogs(t, &logs, "setup failed")
}

func TestRuntimeSetup(t *testing.T) {
	t.Setenv("CODEX_HOME", "")

	previous := otel.GetErrorHandler()

	t.Cleanup(func() { otel.SetErrorHandler(previous) })

	var logs bytes.Buffer

	runtime := newRuntime(
		t.Context(),
		slog.New(slog.NewJSONHandler(&logs, nil)),
		export.Options{Protocol: "unknown", Endpoint: ""},
	)
	assert.Len(t, runtime.Registry(t.TempDir()), 3)
	registry, registryErr := runtime.NewRegistry("", "primary")
	require.NoError(t, registryErr)
	assert.Empty(t, registry)

	provider, err := runtime.NewProvider(t.Context())
	require.ErrorIs(t, err, export.ErrProtocol)
	assert.Nil(t, provider)
	assert.Empty(t, logs.String(), "building the runtime installs no export error handler that logs")
}

var errRejected = errors.New("rejected: 400 Bad Request")

func TestExportErrorHandlerLogsOncePerError(t *testing.T) {
	t.Parallel()

	var logs bytes.Buffer

	handler := exportErrorHandler(t.Context(), slog.New(slog.NewJSONHandler(&logs, nil)))
	unreachable := fmt.Errorf("send: %w", &net.OpError{
		Op: "dial", Net: "tcp", Source: nil, Addr: nil, Err: errors.ErrUnsupported,
	})

	for range 10 {
		handler(unreachable)
	}

	assertExportFailed(t, &logs, "unreachable")

	handler(errRejected)
	assertExportFailed(t, &logs, "rejected")
	handler(unreachable)
	assertLogs(t, &logs, "")

	// Past the bound the remembered set is cleared, so an error evicted that way is logged again.
	for i := range maxExportErrors {
		handler(fmt.Errorf("%w: %d", errRejected, i))
	}

	logs.Reset()
	handler(errRejected)
	assertExportFailed(t, &logs, "rejected")
}

// The test swaps the process's stderr and error handler, so it can't run in parallel with other tests.
//
//nolint:paralleltest // The swapped file and handler are process-wide.
func TestRunReportsExportFailuresOnLocalStderr(t *testing.T) {
	previous := otel.GetErrorHandler()

	t.Cleanup(func() { otel.SetErrorHandler(previous) })

	diagnostic, err := os.CreateTemp(t.TempDir(), "diagnostic")
	require.NoError(t, err)

	//nolint:reassign // Run builds its logger on os.Stderr, so the test replaces it for its own run.
	defer func(stderr *os.File) { os.Stderr = stderr }(os.Stderr)

	//nolint:reassign // Run builds its logger on os.Stderr, so the test replaces it for its own run.
	os.Stderr = diagnostic

	assert.Equal(t, 0, Run(t.Context(), []string{versionCommand}))
	otel.Handle(errors.ErrUnsupported)

	_, err = diagnostic.Seek(0, io.SeekStart)
	require.NoError(t, err)
	assertExportFailed(t, readerBuffer(t, diagnostic), "rejected")
}

func readerBuffer(t *testing.T, reader io.Reader) *bytes.Buffer {
	t.Helper()

	var buffer bytes.Buffer

	_, err := buffer.ReadFrom(reader)
	require.NoError(t, err)

	return &buffer
}

func assertExportFailed(t *testing.T, logs *bytes.Buffer, class string) {
	t.Helper()

	var entry map[string]any

	require.NoError(t, json.NewDecoder(logs).Decode(&entry))
	assert.Equal(t, "export failed", entry["msg"])
	assert.Equal(t, class, entry["class"])
	assert.NotEqual(t, readClass, entry["class"])
	logs.Reset()
}

func TestCodexFlags(t *testing.T) {
	t.Setenv("CODEX_HOME", "synthetic-env-home")

	for _, testCase := range []struct {
		home    string
		account string
		args    []string
	}{
		{args: []string{serveCommand}, home: "synthetic-env-home", account: "primary"},
		{
			args:    []string{serveCommand, "--codex-home=synthetic-flag-home", "--codex-account=work_2-a"},
			home:    "synthetic-flag-home",
			account: testAccount,
		},
		{args: []string{serveCommand, "--codex-home="}, home: "", account: "primary"},
	} {
		options, err := parseServe(testCase.args)
		require.NoError(t, err)
		assert.Equal(t, testCase.home, options.codexHome)
		assert.Equal(t, testCase.account, options.codexAccount)
	}

	t.Setenv("CODEX_HOME", "")

	options, err := parseServe([]string{serveCommand})
	require.NoError(t, err)
	assert.Empty(t, options.codexHome)
}

func TestCodexRuntime(t *testing.T) {
	t.Setenv("CODEX_HOME", "")

	previous := otel.GetErrorHandler()

	t.Cleanup(func() { otel.SetErrorHandler(previous) })
	home := t.TempDir()
	directory := filepath.Join(home, "sessions", "2026", "01", "02")
	require.NoError(t, os.MkdirAll(directory, 0o700))
	require.NoError(
		t,
		os.WriteFile(
			filepath.Join(directory, "rollout-example.jsonl"),
			[]byte(
				`{"timestamp":"2026-01-02T03:04:05Z","type":"event_msg",`+
					`"payload":{"type":"token_count","rate_limits":`+
					`{"primary":{"used_percent":10,"window_minutes":60},`+
					`"secondary":{"used_percent":25,"window_minutes":10080}}}}`,
			),
			0o600,
		),
	)

	for _, account := range []string{testAccount, "invalid@alias"} {
		var out, logs bytes.Buffer

		logger := slog.New(slog.NewJSONHandler(&logs, nil))
		runtime := newRuntime(t.Context(), logger, export.Options{Protocol: "", Endpoint: ""})
		sdk := sdkmetric.NewMeterProvider()

		t.Cleanup(func() { require.NoError(t, sdk.Shutdown(context.Background())) })

		stub := &provider{
			MeterProvider: sdk,
			shutdownErr:   nil,
			deadline:      time.Time{},
			shutdownAt:    time.Time{},
			stopped:       false,
		}
		runtime.NewProvider = func(context.Context) (Provider, error) { return stub, nil }
		ctx, cancel := context.WithCancel(t.Context())
		cancel()

		if account == testAccount {
			// Verify the factory receives the configured home and alias.
			register := runtime.NewRegistry
			runtime.NewRegistry = func(gotHome, gotAccount string) (capacity.Registry, error) {
				assert.Equal(t, home, gotHome)
				assert.Equal(t, account, gotAccount)
				registry, err := register(gotHome, gotAccount)
				require.NoError(t, err)
				readings, failures := registry.Read(t.Context(), time.Time{})
				assert.Empty(t, failures)
				require.Len(t, readings, 1)
				assert.Equal(t, account, readings[0].Account)
				assert.Equal(t, "7d", readings[0].Window)

				return registry, nil
			}
			assert.Equal(
				t,
				0,
				runtime.Run(
					ctx,
					withSpool([]string{serveCommand, "--codex-home=" + home, "--codex-account=" + account}),
					&out,
					logger,
				),
			)
			assert.Contains(t, logs.String(), `"source":"codex_rollout","class":"canceled"`)
			assert.Contains(t, logs.String(), `"msg":"codex windows","account":"work_2-a","windows_seen":[60,10080]`)
		} else {
			assert.Equal(
				t,
				1,
				runtime.Run(ctx, withSpool([]string{serveCommand, "--codex-account=" + account}), &out, logger),
			)
			assertLogs(t, &logs, invalidCommand)
		}

		assert.Empty(t, out.String())
	}
}

func assertLogs(t *testing.T, logs *bytes.Buffer, message string) {
	t.Helper()

	decoder := json.NewDecoder(logs)

	if message != "" {
		var entry map[string]any
		require.NoError(t, decoder.Decode(&entry))
		assert.Equal(t, message, entry["msg"])
		assert.Equal(t, "ERROR", entry["level"])

		class := readClass
		if message == invalidCommand {
			class = "arguments"
		}

		assert.Equal(t, class, entry["class"])
		assert.Len(t, entry, 4)
	}

	var trailing any
	require.ErrorIs(t, decoder.Decode(&trailing), io.EOF)
}

type provider struct {
	metric.MeterProvider

	shutdownErr error
	deadline    time.Time
	shutdownAt  time.Time
	stopped     bool
}

func (stub *provider) Shutdown(ctx context.Context) error {
	stub.stopped = true
	stub.deadline, _ = ctx.Deadline()
	stub.shutdownAt = time.Now()

	if ctx.Err() != nil {
		return errors.Join(ctx.Err())
	}

	return stub.shutdownErr
}

type failingMeter struct{ metric.Meter }

//nolint:ireturn // The SDK requires this interface return type.
func (failingMeter) Float64ObservableGauge(
	string,
	...metric.Float64ObservableGaugeOption,
) (metric.Float64ObservableGauge, error) {
	return nil, errors.ErrUnsupported
}

type failingProvider struct{ metric.MeterProvider }

//nolint:ireturn // The SDK requires this interface return type.
func (failingProvider) Meter(string, ...metric.MeterOption) metric.Meter {
	return failingMeter{Meter: nil}
}

type runCase struct {
	output      string
	args        []string
	want        int
	setupErr    bool
	meterErr    bool
	shutdownErr bool
}

func runCases() []runCase {
	return []runCase{
		{
			args:        []string{versionCommand},
			setupErr:    false,
			meterErr:    false,
			shutdownErr: false,
			want:        0,
			output:      versionLine,
		},
		{args: nil, setupErr: false, meterErr: false, shutdownErr: false, want: 1, output: ""},
		{args: []string{unknownCommand}, setupErr: false, meterErr: false, shutdownErr: false, want: 1, output: ""},
		{
			args:        []string{versionCommand, extraArgument},
			setupErr:    false,
			meterErr:    false,
			shutdownErr: false,
			want:        1,
			output:      "",
		},
		{
			args:        []string{serveCommand, invalidInterval},
			setupErr:    false,
			meterErr:    false,
			shutdownErr: false,
			want:        1,
			output:      "",
		},
		{
			args:        []string{serveCommand, zeroInterval},
			setupErr:    false,
			meterErr:    false,
			shutdownErr: false,
			want:        1,
			output:      "",
		},
		{
			args:        []string{serveCommand, "--interval=-1s"},
			setupErr:    false,
			meterErr:    false,
			shutdownErr: false,
			want:        1,
			output:      "",
		},
		{
			args:        []string{serveCommand, extraArgument},
			setupErr:    false,
			meterErr:    false,
			shutdownErr: false,
			want:        1,
			output:      "",
		},
		{
			args:        []string{serveCommand, "--endpoint=unused"},
			setupErr:    false,
			meterErr:    false,
			shutdownErr: false,
			want:        1,
			output:      "",
		},
		{args: []string{serveCommand}, setupErr: true, meterErr: false, shutdownErr: false, want: 1, output: ""},
		{args: []string{serveCommand}, setupErr: false, meterErr: true, shutdownErr: false, want: 1, output: ""},
		{args: []string{serveCommand}, setupErr: false, meterErr: false, shutdownErr: true, want: 1, output: ""},
		{args: []string{serveCommand}, setupErr: false, meterErr: false, shutdownErr: false, want: 0, output: ""},
		{
			args:        []string{serveCommand, "--interval=2s"},
			setupErr:    false,
			meterErr:    false,
			shutdownErr: false,
			want:        0,
			output:      "",
		},
	}
}

func TestRun(t *testing.T) {
	t.Parallel()

	cases := runCases()

	for _, testCase := range cases {
		ctx, cancel := context.WithCancel(t.Context())
		cancel()

		var out, logs bytes.Buffer

		logger := slog.New(slog.NewJSONHandler(&logs, nil))
		sdk := sdkmetric.NewMeterProvider()

		t.Cleanup(func() { require.NoError(t, sdk.Shutdown(context.Background())) })

		stub := &provider{
			MeterProvider: sdk, shutdownErr: nil, stopped: false,
			deadline: time.Time{}, shutdownAt: time.Time{},
		}
		if testCase.meterErr {
			stub.MeterProvider = failingProvider{MeterProvider: nil}
		}

		if testCase.shutdownErr {
			stub.shutdownErr = errors.ErrUnsupported
		}

		calls := 0
		runtime := Runtime{
			NewRegistry: nil,
			Usage:       nil,
			ClaudeUsage: nil,
			Registry: func(dir string) capacity.Registry {
				assert.Equal(t, filepath.Join("spool", "test"), dir)

				return capacity.Registry{{Name: codexSource, Source: sourceFunc(
					func(got context.Context, _ time.Time) ([]capacity.Reading, error) {
						assert.Equal(t, ctx, got)

						calls++

						return nil, nil
					},
				)}}
			},
			NewProvider: func(context.Context) (Provider, error) {
				if testCase.setupErr {
					return nil, errors.ErrUnsupported
				}

				return stub, nil
			},
		}
		started := time.Now()

		assert.Equal(t, testCase.want, runtime.Run(ctx, withSpool(testCase.args), &out, logger))
		assert.Equal(t, testCase.output, out.String())
		assertRunState(t, testCase, stub, calls, started)
		assertLogs(t, &logs, testCase.message())
	}
}

func assertRunState(t *testing.T, testCase runCase, stub *provider, calls int, started time.Time) {
	t.Helper()

	if testCase.want == 0 && testCase.output == "" || testCase.meterErr || testCase.shutdownErr {
		assert.True(t, stub.stopped)
		assert.WithinRange(t, stub.deadline, started.Add(5*time.Second), stub.shutdownAt.Add(5*time.Second))

		if testCase.meterErr {
			assert.Zero(t, calls)
		} else {
			assert.Equal(t, 1, calls)
		}
	} else {
		assert.False(t, stub.stopped)
		assert.Zero(t, calls)
	}
}

func (testCase runCase) message() string {
	switch {
	case testCase.setupErr || testCase.meterErr:
		return "setup failed"
	case testCase.shutdownErr:
		return "shutdown failed"
	case testCase.want != 0:
		return invalidCommand
	default:
		return ""
	}
}

type sourceFunc func(context.Context, time.Time) ([]capacity.Reading, error)

func (f sourceFunc) Read(ctx context.Context, now time.Time) ([]capacity.Reading, error) {
	return f(ctx, now)
}

func TestServe(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithCancel(t.Context())
	defer cancel()

	now := time.Unix(100000, 0)
	reader := sdkmetric.NewManualReader()
	sdk := sdkmetric.NewMeterProvider(sdkmetric.WithReader(reader))

	t.Cleanup(func() { require.NoError(t, sdk.Shutdown(context.Background())) })

	collector, err := export.New(sdk.Meter("test"), func() time.Time { return now })
	require.NoError(t, err)

	var logs bytes.Buffer

	logger := slog.New(slog.NewJSONHandler(&logs, nil))
	calls := 0
	registry := capacity.Registry{
		{Name: "claude_statusline", Source: sourceFunc(func(context.Context, time.Time) ([]capacity.Reading, error) {
			return nil, errors.ErrUnsupported
		})},
		{
			Name: codexSource,
			Source: sourceFunc(func(got context.Context, observed time.Time) ([]capacity.Reading, error) {
				assert.Equal(t, ctx, got)
				assert.Equal(t, now, observed)

				calls++
				if calls == 2 {
					cancel()
				}

				return []capacity.Reading{{
					Bucket: "", Vendor: "openai", Window: "5h", Account: "work", Source: codexSource,
					UsedRatio: float64(calls) / 10, ResetAt: time.Time{}, ObservedAt: observed,
				}}, nil
			}),
		},
	}

	ticks := make(chan time.Time, 1)
	ticks <- now

	Serve(ctx, registry, collector, logger, ticks, func() time.Time { return now })
	assert.Equal(t, 2, calls)

	var metrics metricdata.ResourceMetrics
	require.NoError(t, reader.Collect(t.Context(), &metrics))
	require.Len(t, metrics.ScopeMetrics, 1)
	require.Len(t, metrics.ScopeMetrics[0].Metrics, 2)

	for _, m := range metrics.ScopeMetrics[0].Metrics {
		gauge, ok := m.Data.(metricdata.Gauge[float64])
		require.True(t, ok)
		require.Len(t, gauge.DataPoints, 1)

		if m.Name == utilizationGauge {
			assert.InDelta(t, 0.2, gauge.DataPoints[0].Value, 0)
		}
	}

	decoder := json.NewDecoder(&logs)

	for range 2 {
		var entry map[string]any
		require.NoError(t, decoder.Decode(&entry))
		assert.Equal(t, "claude_statusline", entry["source"])
		assert.Equal(t, readClass, entry["class"])
		assert.NotContains(t, entry, "error")
	}

	var trailing any
	require.ErrorIs(t, decoder.Decode(&trailing), io.EOF)
}

func withSpool(args []string) []string {
	if len(args) > 0 && args[0] == serveCommand {
		return append([]string{serveCommand, "--spool-dir=" + filepath.Join("spool", "test")}, args[1:]...)
	}

	return args
}
