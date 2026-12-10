// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package telemetry_test

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync"
	"testing"
	"time"

	"go.opentelemetry.io/otel/trace"
	"google.golang.org/protobuf/proto"

	logspb "go.opentelemetry.io/proto/otlp/collector/logs/v1"
	tracepb "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	commonpb "go.opentelemetry.io/proto/otlp/common/v1"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/telemetry"
	sharedtelemetry "go.tbhb.dev/tbhbdev/factory/support/telemetry"
)

const (
	sentinel     = "SENTINEL-4f1c9a"
	exportStatus = 3
)

// parentIDs returns the remote parent's trace and span IDs.
func parentIDs() (trace.TraceID, trace.SpanID) {
	return trace.TraceID{1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16}, trace.SpanID{8, 7, 6, 5, 4, 3, 2, 1}
}

// checkAttributes asserts the command, exit status and duration of an exported signal.
func checkAttributes(t *testing.T, name string, attrs []*commonpb.KeyValue) {
	t.Helper()

	got := attrValues(attrs)
	if got["tbhbdev.command"] != "hook|0" ||
		got["tbhbdev.exit_status"] != "|3" ||
		!strings.HasPrefix(got["tbhbdev.duration_ms"], "|") {
		t.Errorf("%s attributes = %v", name, got)
	}
}

// attrValues flattens exported attributes into string|int value text by key.
func attrValues(attrs []*commonpb.KeyValue) map[string]string {
	values := make(map[string]string, len(attrs))
	for _, attr := range attrs {
		values[attr.GetKey()] = fmt.Sprintf("%s|%d", attr.GetValue().GetStringValue(), attr.GetValue().GetIntValue())
	}

	return values
}

type receiver struct {
	server *httptest.Server
	bodies sync.Map
}

// newReceiver decodes what the exporters send. A stalled receiver holds each
// request until the test ends.
func newReceiver(t *testing.T, stall bool) *receiver {
	t.Helper()

	recv := new(receiver)
	release := make(chan struct{})
	recv.server = httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, request *http.Request) {
		if stall {
			select {
			case <-release:
			case <-request.Context().Done():
			}

			return
		}

		body, err := io.ReadAll(request.Body)
		if err != nil {
			response.WriteHeader(http.StatusBadRequest)

			return
		}

		recv.bodies.Store(request.URL.Path, string(body))
		response.WriteHeader(http.StatusOK)
	}))

	t.Cleanup(func() {
		close(release)
		recv.server.Close()
	})

	return recv
}

func (r *receiver) body(path string) []byte {
	body, _ := r.bodies.Load(path)

	return fmt.Append(nil, body)
}

func settings(endpoint string, disabled, allowed bool) sharedtelemetry.Settings {
	var set sharedtelemetry.Settings

	set.Endpoint, set.Disabled, set.Allowed = endpoint, disabled, allowed

	return set
}

// parentContext carries a remote parent span that the exported span must inherit.
func parentContext(t *testing.T) context.Context {
	t.Helper()

	var cfg trace.SpanContextConfig

	cfg.TraceID, cfg.SpanID = parentIDs()
	cfg.TraceFlags, cfg.Remote = trace.FlagsSampled, true

	return trace.ContextWithRemoteSpanContext(t.Context(), trace.NewSpanContext(cfg))
}

func observe(t *testing.T, set sharedtelemetry.Settings, flush time.Duration) (int, string, string) {
	t.Helper()

	var stdout, stderr bytes.Buffer

	exp := telemetry.Exporter{Settings: set, FlushTimeout: flush}
	code := exp.Observe(parentContext(t), "hook", func(context.Context) int {
		stdout.WriteString("out " + sentinel)
		stderr.WriteString("err")

		return exportStatus
	})

	return code, stdout.String(), stderr.String()
}

// first returns the first item, or a zero item when the export is empty so the
// assertions fail instead of panicking.
func first[T any](items []*T) *T { return append(items, new(T))[0] }

func TestObserveExportsSpanAndLog(t *testing.T) {
	t.Parallel()

	recv := newReceiver(t, false)
	code, stdout, stderr := observe(t, settings(recv.server.URL, false, true), 5*time.Second)

	if code != exportStatus || stdout != "out "+sentinel || stderr != "err" {
		t.Fatalf("result = %d %q %q", code, stdout, stderr)
	}

	var traces tracepb.ExportTraceServiceRequest

	var logs logspb.ExportLogsServiceRequest

	err := errors.Join(
		proto.Unmarshal(recv.body("/v1/traces"), &traces),
		proto.Unmarshal(recv.body("/v1/logs"), &logs),
	)
	if err != nil {
		t.Fatalf("decode exports: %v", err)
	}

	span := first(first(first(traces.GetResourceSpans()).GetScopeSpans()).GetSpans())
	record := first(first(first(logs.GetResourceLogs()).GetScopeLogs()).GetLogRecords())

	traceID, spanID := span.GetTraceId(), span.GetSpanId()
	if len(traceID) != 16 || len(spanID) != 8 ||
		!bytes.Equal(traceID, record.GetTraceId()) || !bytes.Equal(spanID, record.GetSpanId()) {
		t.Errorf("span IDs %x %x differ from log IDs %x %x", traceID, spanID, record.GetTraceId(), record.GetSpanId())
	}

	parentTrace, parentSpan := parentIDs()
	if !bytes.Equal(traceID, parentTrace[:]) || !bytes.Equal(span.GetParentSpanId(), parentSpan[:]) {
		t.Errorf("span trace %x parent %x, want trace %x parent %x",
			traceID, span.GetParentSpanId(), parentTrace[:], parentSpan[:])
	}

	checkAttributes(t, "span", span.GetAttributes())
	checkAttributes(t, "log", record.GetAttributes())

	if span.GetStatus().GetCode().String() != "STATUS_CODE_ERROR" {
		t.Errorf("span status = %v", span.GetStatus())
	}

	if bytes.Contains(append(recv.body("/v1/traces"), recv.body("/v1/logs")...), []byte(sentinel)) {
		t.Error("sentinel leaked into an export")
	}
}

func TestParentFromEnvSetsExportedTraceID(t *testing.T) {
	t.Parallel()

	parentTrace, parentSpan := parentIDs()
	env := map[string]string{"TRACEPARENT": fmt.Sprintf("00-%s-%s-01", parentTrace, parentSpan)}
	ctx := telemetry.ParentFromEnv(t.Context(), func(key string) string { return env[key] })
	recv := newReceiver(t, false)
	exp := telemetry.Exporter{Settings: settings(recv.server.URL, false, true), FlushTimeout: 5 * time.Second}

	exp.Observe(ctx, "hook", func(context.Context) int { return 0 })

	var traces tracepb.ExportTraceServiceRequest

	err := proto.Unmarshal(recv.body("/v1/traces"), &traces)
	if err != nil {
		t.Fatalf("decode traces: %v", err)
	}

	span := first(first(first(traces.GetResourceSpans()).GetScopeSpans()).GetSpans())
	if !bytes.Equal(span.GetTraceId(), parentTrace[:]) || !bytes.Equal(span.GetParentSpanId(), parentSpan[:]) {
		t.Errorf("span trace %x parent %x, want trace %x parent %x",
			span.GetTraceId(), span.GetParentSpanId(), parentTrace[:], parentSpan[:])
	}
}

func TestObserveKeepsResultWithoutExport(t *testing.T) {
	t.Parallel()

	stalled := newReceiver(t, true)
	tests := []struct {
		name  string
		set   sharedtelemetry.Settings
		flush time.Duration
	}{
		{"off", settings("", true, false), time.Second},
		{"denied", settings("http://203.0.113.9:4318", false, false), time.Second},
		{"stalled", settings(stalled.server.URL, false, true), 100 * time.Millisecond},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			start := time.Now()
			code, stdout, stderr := observe(t, test.set, test.flush)

			if elapsed := time.Since(start); elapsed > time.Second {
				t.Errorf("returned after %v, want within the flush deadline", elapsed)
			}

			if code != exportStatus || stdout != "out "+sentinel || stderr != "err" {
				t.Errorf("result = %d %q %q", code, stdout, stderr)
			}
		})
	}
}

func TestNewExporterSharesOneHundredMilliseconds(t *testing.T) {
	t.Parallel()

	if got := telemetry.NewExporter().FlushTimeout; got != 100*time.Millisecond {
		t.Errorf("FlushTimeout = %v, want 100ms", got)
	}
}
