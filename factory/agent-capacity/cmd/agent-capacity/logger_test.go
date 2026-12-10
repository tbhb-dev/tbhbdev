// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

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

	assert.Equal(t, 1, run(nil))
	assert.Equal(t, 0, run([]string{versionCommand}))
	assert.Equal(t, 1, run([]string{unknownCommand, unknownCommand}))
	assert.Equal(t, 2, run([]string{sessionRoute, unknownCommand}))
	assert.Equal(t, 2, run([]string{sessionRoute, runSubcommand}))

	args := []string{serveCommand, zeroInterval}
	assert.Equal(t, 1, run(args))

	status = http.StatusBadRequest

	assert.Equal(t, 1, run(args))

	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", "unknown")
	assert.Equal(t, 1, run(args), "an invalid setting stops startup")

	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", "")
	t.Setenv("OTEL_RESOURCE_ATTRIBUTES", "malformed")
	assert.Equal(t, 1, run(args), "a log setup failure keeps the stderr logger")
}
