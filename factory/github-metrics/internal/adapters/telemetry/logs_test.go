// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package telemetry_test

import (
	"bytes"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"go.opentelemetry.io/otel/trace"
	"google.golang.org/protobuf/proto"

	logspb "go.opentelemetry.io/proto/otlp/collector/logs/v1"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/telemetry"
)

func TestNewLoggerExportsAndKeepsStandardOutput(t *testing.T) {
	t.Parallel()

	bodies := make(chan []byte, 1)
	server := httptest.NewServer(http.HandlerFunc(func(resp http.ResponseWriter, r *http.Request) {
		body, readErr := io.ReadAll(r.Body)
		if readErr != nil || r.URL.Path != "/v1/logs" {
			resp.WriteHeader(http.StatusBadRequest)

			return
		}

		bodies <- body

		resp.WriteHeader(http.StatusOK)
	}))

	defer server.Close()

	var stdout bytes.Buffer

	log, shutdown, err := telemetry.NewLogger(t.Context(), "test-service", "test-version",
		telemetry.Settings{Endpoint: server.URL, Enabled: true},
		slog.NewJSONHandler(&stdout, nil))
	if err != nil {
		t.Fatal(err)
	}

	traceID := trace.TraceID{1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16}
	ctx := trace.ContextWithSpanContext(t.Context(), sampledSpan(traceID))

	log.InfoContext(ctx, "accepted delivery", "delivery", "abc-123")

	err = shutdown(t.Context())
	if err != nil {
		t.Fatal(err)
	}

	if !strings.Contains(stdout.String(), `"msg":"accepted delivery"`) {
		t.Errorf("standard output = %q, want the JSON line", stdout.String())
	}

	var request logspb.ExportLogsServiceRequest

	err = proto.Unmarshal(<-bodies, &request)
	if err != nil {
		t.Fatal(err)
	}

	record := request.GetResourceLogs()[0].GetScopeLogs()[0].GetLogRecords()[0]
	if got := record.GetBody().GetStringValue(); got != "accepted delivery" {
		t.Errorf("body = %q, want %q", got, "accepted delivery")
	}

	if !bytes.Equal(record.GetTraceId(), traceID[:]) {
		t.Errorf("trace ID = %x, want %x", record.GetTraceId(), traceID[:])
	}
}

func TestNewLoggerWhenDisabled(t *testing.T) {
	t.Parallel()

	var stdout bytes.Buffer

	log, shutdown, err := telemetry.NewLogger(t.Context(), "test-service", "test-version",
		telemetry.Settings{Endpoint: "http://127.0.0.1:1", Enabled: false},
		slog.NewJSONHandler(&stdout, nil))
	if err != nil {
		t.Fatal(err)
	}

	log.InfoContext(t.Context(), "kept")

	err = shutdown(t.Context())
	if err != nil {
		t.Fatal(err)
	}

	if !strings.Contains(stdout.String(), `"msg":"kept"`) {
		t.Errorf("standard output = %q, want the JSON line", stdout.String())
	}
}

func sampledSpan(traceID trace.TraceID) trace.SpanContext {
	//nolint:exhaustruct_v5 // The test needs no trace state and no remote parent.
	return trace.NewSpanContext(trace.SpanContextConfig{
		TraceID:    traceID,
		SpanID:     trace.SpanID{1, 2, 3, 4, 5, 6, 7, 8},
		TraceFlags: trace.FlagsSampled,
	})
}
