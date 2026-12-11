// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli //nolint:testpackage // The tests call private command wiring and inject its providers.

import (
	"bytes"
	"context"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"go.opentelemetry.io/otel"

	sdklog "go.opentelemetry.io/otel/sdk/log"
)

type recordingLogs struct {
	records []sdklog.Record
}

func (r *recordingLogs) Export(_ context.Context, records []sdklog.Record) error {
	for i := range records {
		r.records = append(r.records, records[i].Clone())
	}

	return nil
}

func (*recordingLogs) Shutdown(context.Context) error   { return nil }
func (*recordingLogs) ForceFlush(context.Context) error { return nil }

func TestCollectorLogsReachOTelProvider(t *testing.T) {
	t.Parallel()

	var (
		stderr   bytes.Buffer
		exported recordingLogs
	)

	provider := sdklog.NewLoggerProvider(sdklog.WithProcessor(sdklog.NewSimpleProcessor(&exported)))
	logger := collectorLogger(&stderr, provider)

	logger.ErrorContext(t.Context(), "source read failed", "class", "read")

	require.Len(t, exported.records, 1)
	assert.Equal(t, "source read failed", exported.records[0].Body().AsString())
	assert.Equal(t, 1, exported.records[0].AttributesLen())
	assertLogs(t, &stderr, "source read failed")
}

func TestRunExportLogs(t *testing.T) {
	status := http.StatusOK
	server := httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, _ *http.Request) {
		response.WriteHeader(status)
	}))
	t.Cleanup(server.Close)

	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", server.URL)
	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", "")
	t.Setenv("OTEL_EXPORTER_OTLP_PROTOCOL", "")
	t.Setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")
	t.Setenv("TBHB_TELEMETRY_ENDPOINT", "invalid")

	assert.Equal(t, 1, Run(t.Context(), nil))
	assert.Equal(t, 0, Run(t.Context(), []string{versionCommand}))
	assert.Equal(t, 1, Run(t.Context(), []string{unknownCommand, unknownCommand}))
	assert.Equal(t, 2, Run(t.Context(), []string{sessionRoute, unknownCommand}))
	assert.Equal(t, 2, Run(t.Context(), []string{sessionRoute, runSubcommand}))

	args := []string{serveCommand, zeroInterval}
	assert.Equal(t, 1, Run(t.Context(), args))

	status = http.StatusBadRequest

	assert.Equal(t, 1, Run(t.Context(), args))

	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", "unknown")
	assert.Equal(t, 1, Run(t.Context(), args), "an invalid setting stops startup")

	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", "")
	t.Setenv("OTEL_RESOURCE_ATTRIBUTES", "malformed")
	assert.Equal(t, 1, Run(t.Context(), args), "a log setup failure keeps the stderr logger")
}

func TestSharedTelemetryEndpointIsEmptyWhenTheSDKIsDisabled(t *testing.T) {
	t.Setenv("OTEL_SDK_DISABLED", "true")
	t.Setenv("TBHB_TELEMETRY_ENDPOINT", "http://127.0.0.1:4318")

	assert.Empty(t, sharedTelemetryEndpoint())
}

func TestSharedTelemetryEndpoint(t *testing.T) {
	for _, testCase := range []struct {
		name, genericProtocol, signalProtocol string
		logsPath, metricsPath                 string
		useSignalEndpoints                    bool
	}{
		{"default protocol", "", "", "/shared/v1/logs", "/shared/v1/metrics", false},
		{"generic protocol", httpProtocol, "", "/shared/v1/logs", "/shared/v1/metrics", false},
		{"signal protocol", "grpc", httpProtocol, "/custom-logs", "/custom-metrics", true},
	} {
		t.Run(testCase.name, func(t *testing.T) {
			paths := make(chan string, 2)
			server := httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, request *http.Request) {
				paths <- request.URL.Path

				response.WriteHeader(http.StatusOK)
			}))

			t.Cleanup(server.Close)

			logsEndpoint, metricsEndpoint := "", ""
			if testCase.useSignalEndpoints {
				logsEndpoint, metricsEndpoint = server.URL+testCase.logsPath, server.URL+testCase.metricsPath
			}

			t.Setenv("OTEL_SDK_DISABLED", "")
			t.Setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")
			t.Setenv("TBHB_TELEMETRY_ENDPOINT", server.URL+"/shared")
			t.Setenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", logsEndpoint)
			t.Setenv("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", metricsEndpoint)
			t.Setenv("OTEL_EXPORTER_OTLP_PROTOCOL", testCase.genericProtocol)
			t.Setenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", testCase.signalProtocol)
			t.Setenv("OTEL_EXPORTER_OTLP_METRICS_PROTOCOL", testCase.signalProtocol)

			previous := otel.GetErrorHandler()

			t.Cleanup(func() { otel.SetErrorHandler(previous) })

			ctx := t.Context()
			discard := slog.New(slog.DiscardHandler)
			base, err := readSettings(os.LookupEnv, nil)
			require.NoError(t, err)

			base = base.withSharedEndpoint(sharedTelemetryEndpoint())
			logger, flush := exportLogs(ctx, discard, base.logs)
			logger.InfoContext(ctx, "collector started")

			flush()

			runtime := newRuntime(ctx, discard, base.metrics)
			provider, err := runtime.NewProvider(ctx)
			require.NoError(t, err)
			counter, err := provider.Meter("test").Int64Counter("test.requests")
			require.NoError(t, err)
			counter.Add(ctx, 1)
			require.NoError(t, provider.Shutdown(ctx))

			require.Len(t, paths, 2)
			assert.Equal(t, testCase.logsPath, <-paths)
			assert.Equal(t, testCase.metricsPath, <-paths)
		})
	}
}
