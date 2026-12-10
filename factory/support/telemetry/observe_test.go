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
	"os"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/trace"
	"google.golang.org/protobuf/proto"

	logspb "go.opentelemetry.io/proto/otlp/collector/logs/v1"
	tracepb "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	commonpb "go.opentelemetry.io/proto/otlp/common/v1"

	"go.tbhb.dev/tbhbdev/factory/support/telemetry"
)

const (
	sentinel     = "SENTINEL-4f1c9a"
	exportStatus = 3
	serviceName  = "test-command-tool"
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
	server   *httptest.Server
	bodies   sync.Map
	logPosts atomic.Int32
}

// newReceiver decodes what the exporters send. A stalled receiver holds each
// request until the test ends.
func newReceiver(t *testing.T, status int) *receiver {
	t.Helper()

	recv := new(receiver)
	release := make(chan struct{})
	recv.server = httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, request *http.Request) {
		if status == 0 {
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

		if request.URL.Path == "/v1/logs" {
			recv.logPosts.Add(1)
		}

		response.WriteHeader(status)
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

func exporter(t *testing.T, endpoint string) telemetry.Exporter {
	t.Helper()

	t.Setenv("OTEL_EXPORTER_OTLP_ENDPOINT", endpoint)
	t.Setenv("TBHB_TELEMETRY_ALLOW_HOSTS", "localhost")

	return telemetry.NewExporter(serviceName)
}

// parentContext carries a remote parent span that the exported span must inherit.
func parentContext(t *testing.T) context.Context {
	t.Helper()

	var cfg trace.SpanContextConfig

	cfg.TraceID, cfg.SpanID = parentIDs()
	cfg.TraceFlags, cfg.Remote = trace.FlagsSampled, true

	return trace.ContextWithRemoteSpanContext(t.Context(), trace.NewSpanContext(cfg))
}

func observe(t *testing.T, exp telemetry.Exporter) (int, string, string) {
	t.Helper()

	var stdout, stderr bytes.Buffer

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
	t.Setenv("OTEL_SDK_DISABLED", "false")

	recv := newReceiver(t, http.StatusOK)
	code, stdout, stderr := observe(t, exporter(t, recv.server.URL))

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

	resourceSpans := first(traces.GetResourceSpans())
	resourceLogs := first(logs.GetResourceLogs())
	span := first(first(resourceSpans.GetScopeSpans()).GetSpans())
	record := first(first(resourceLogs.GetScopeLogs()).GetLogRecords())

	for _, attrs := range [][]*commonpb.KeyValue{
		resourceSpans.GetResource().GetAttributes(), resourceLogs.GetResource().GetAttributes(),
	} {
		if got := attrValues(attrs)["service.name"]; got != serviceName+"|0" {
			t.Errorf("service.name = %q, want %s", got, serviceName)
		}
	}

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
	parentTrace, parentSpan := parentIDs()
	t.Setenv("TRACEPARENT", fmt.Sprintf("00-%s-%s-01", parentTrace, parentSpan))
	t.Setenv("TRACESTATE", "")
	t.Setenv("OTEL_SDK_DISABLED", "false")

	ctx := telemetry.ParentFromEnv(t.Context())
	recv := newReceiver(t, http.StatusOK)
	exp := exporter(t, recv.server.URL)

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

func TestObserveKeepsResultWhenExportFails(t *testing.T) {
	working := newReceiver(t, http.StatusOK)
	failed := newReceiver(t, http.StatusBadRequest)
	stalled := newReceiver(t, 0)
	tests := []struct {
		name     string
		endpoint string
		disabled bool
	}{
		{"off", working.server.URL, true},
		{"denied", "http://203.0.113.9:4318", false},
		{"failed", failed.server.URL, false},
		{"stalled", stalled.server.URL, false},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Setenv("OTEL_SDK_DISABLED", strconv.FormatBool(test.disabled))

			exp := exporter(t, test.endpoint)
			start := time.Now()
			code, stdout, stderr := observe(t, exp)

			if elapsed := time.Since(start); elapsed > time.Second {
				t.Errorf("returned after %v, want within the flush deadline", elapsed)
			}

			if code != exportStatus || stdout != "out "+sentinel || stderr != "err" {
				t.Errorf("result = %d %q %q", code, stdout, stderr)
			}
		})
	}

	if got := working.logPosts.Load(); got != 0 {
		t.Errorf("disabled exporter posted %d logs", got)
	}
}

func TestObserveLogsEachCall(t *testing.T) {
	t.Setenv("OTEL_SDK_DISABLED", "false")

	recv := newReceiver(t, http.StatusOK)
	exp := exporter(t, recv.server.URL)

	for call := int32(1); call <= 2; call++ {
		exp.Observe(t.Context(), "hook", func(context.Context) int { return 0 })

		if got := recv.logPosts.Load(); got != call {
			t.Fatalf("log posts after call %d = %d", call, got)
		}

		var logs logspb.ExportLogsServiceRequest

		err := proto.Unmarshal(recv.body("/v1/logs"), &logs)
		if err != nil {
			t.Fatalf("decode logs: %v", err)
		}

		records := first(first(logs.GetResourceLogs()).GetScopeLogs()).GetLogRecords()
		if len(records) != 1 || first(records).GetBody().GetStringValue() != "command hook" {
			t.Errorf("call %d wrote %v, want one command log record", call, records)
		}
	}
}

func TestObserveKeepsProcessErrorHandler(t *testing.T) {
	t.Setenv("OTEL_SDK_DISABLED", "false")

	var reports atomic.Int32

	previous := otel.GetErrorHandler()

	t.Cleanup(func() { otel.SetErrorHandler(previous) })

	otel.SetErrorHandler(otel.ErrorHandlerFunc(func(error) { reports.Add(1) }))

	failed := newReceiver(t, http.StatusBadRequest)
	exp := exporter(t, failed.server.URL)
	observe(t, exp)
	failed.server.Close()
	observe(t, exp)

	if got := reports.Load(); got != 0 {
		t.Errorf("collector errors reached the process error handler: %d", got)
	}

	otel.Handle(os.ErrPermission)

	if got := reports.Load(); got != 1 {
		t.Errorf("process error handler calls = %d, want 1", got)
	}
}
