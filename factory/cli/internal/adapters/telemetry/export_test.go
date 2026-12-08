// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package telemetry_test

import (
	"bytes"
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"google.golang.org/protobuf/proto"

	logspb "go.opentelemetry.io/proto/otlp/collector/logs/v1"
	tracepb "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	commonpb "go.opentelemetry.io/proto/otlp/common/v1"
	logv1 "go.opentelemetry.io/proto/otlp/logs/v1"
	tracev1 "go.opentelemetry.io/proto/otlp/trace/v1"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/telemetry"
)

const (
	sentinel     = "SENTINEL-4f1c9a"
	exportStatus = 3
)

type receiver struct {
	server *httptest.Server
	bodies map[string][]byte
	mu     sync.Mutex
}

// newReceiver decodes what the exporters send. A stalled receiver holds each
// request until the test ends.
func newReceiver(t *testing.T, stall bool) *receiver {
	t.Helper()

	recv := new(receiver)
	recv.bodies = map[string][]byte{}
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

		recv.mu.Lock()
		recv.bodies[request.URL.Path] = body
		recv.mu.Unlock()
		response.WriteHeader(http.StatusOK)
	}))

	t.Cleanup(func() {
		close(release)
		recv.server.Close()
	})

	return recv
}

func (r *receiver) body(path string) []byte {
	r.mu.Lock()
	defer r.mu.Unlock()

	return r.bodies[path]
}

func settings(endpoint string, disabled, allowed bool) telemetry.Settings {
	var set telemetry.Settings

	set.Endpoint, set.Disabled, set.Allowed = endpoint, disabled, allowed

	return set
}

func observe(t *testing.T, set telemetry.Settings, flush time.Duration) (int, string, string) {
	t.Helper()

	var stdout, stderr bytes.Buffer

	exp := telemetry.Exporter{Settings: set, FlushTimeout: flush}
	code := exp.Observe(t.Context(), "hook", func(context.Context) int {
		stdout.WriteString("out " + sentinel)
		stderr.WriteString("err")

		return exportStatus
	})

	return code, stdout.String(), stderr.String()
}

func TestObserveExportsSpanAndLog(t *testing.T) {
	t.Parallel()

	recv := newReceiver(t, false)
	code, stdout, stderr := observe(t, settings(recv.server.URL, false, true), 5*time.Second)

	if code != exportStatus || stdout != "out "+sentinel || stderr != "err" {
		t.Fatalf("result = %d %q %q", code, stdout, stderr)
	}

	var traces tracepb.ExportTraceServiceRequest

	err := proto.Unmarshal(recv.body("/v1/traces"), &traces)
	if err != nil {
		t.Fatalf("decode traces: %v", err)
	}

	var logs logspb.ExportLogsServiceRequest

	err = proto.Unmarshal(recv.body("/v1/logs"), &logs)
	if err != nil {
		t.Fatalf("decode logs: %v", err)
	}

	span := lastSpan(&traces)
	record := lastRecord(&logs)

	checkCorrelated(t, span.GetTraceId(), record.GetTraceId(), 16)
	checkCorrelated(t, span.GetSpanId(), record.GetSpanId(), 8)

	for _, attrs := range [][]string{attrText(span.GetAttributes()), attrText(record.GetAttributes())} {
		got := strings.Join(attrs, ",")
		for _, want := range []string{"command=hook0", "exit_status=3", "duration_ms="} {
			if !strings.Contains(got, want) {
				t.Errorf("attributes %q lack %q", got, want)
			}
		}
	}

	if span.GetStatus().GetCode().String() != "STATUS_CODE_ERROR" {
		t.Errorf("span status = %v", span.GetStatus())
	}

	for _, body := range [][]byte{recv.body("/v1/traces"), recv.body("/v1/logs")} {
		if bytes.Contains(body, []byte(sentinel)) {
			t.Error("sentinel leaked into an export")
		}
	}
}

func TestObserveKeepsResultWithoutExport(t *testing.T) {
	t.Parallel()

	stalled := newReceiver(t, true)
	tests := []struct {
		name  string
		set   telemetry.Settings
		flush time.Duration
	}{
		{"off", settings("", true, false), time.Second},
		{"denied", settings("http://203.0.113.9:4318", false, false), time.Second},
		{"stalled", settings(stalled.server.URL, false, true), 200 * time.Millisecond},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			start := time.Now()
			code, stdout, stderr := observe(t, test.set, test.flush)

			if code != exportStatus || stdout != "out "+sentinel || stderr != "err" {
				t.Errorf("result = %d %q %q", code, stdout, stderr)
			}

			if elapsed := time.Since(start); elapsed > 3*time.Second {
				t.Errorf("run took %v", elapsed)
			}
		})
	}
}

func attrText(attrs []*commonpb.KeyValue) []string {
	out := make([]string, 0, len(attrs))
	for _, kv := range attrs {
		out = append(out, strings.TrimPrefix(kv.GetKey(), "tbhbdev.")+"="+kv.GetValue().GetStringValue()+
			strconv.FormatInt(kv.GetValue().GetIntValue(), 10))
	}

	return out
}

func checkCorrelated(t *testing.T, spanID, logID []byte, size int) {
	t.Helper()

	if len(spanID) != size || !bytes.Equal(spanID, logID) {
		t.Errorf("span ID %x and log ID %x differ or are not %d bytes", spanID, logID, size)
	}
}

// lastSpan returns the last span in the request, or nil when it has none.
func lastSpan(req *tracepb.ExportTraceServiceRequest) *tracev1.Span {
	var span *tracev1.Span

	for _, resource := range req.GetResourceSpans() {
		for _, scope := range resource.GetScopeSpans() {
			for _, got := range scope.GetSpans() {
				span = got
			}
		}
	}

	return span
}

// lastRecord returns the last log record in the request, or nil when it has none.
func lastRecord(req *logspb.ExportLogsServiceRequest) *logv1.LogRecord {
	var records []*logv1.LogRecord

	for _, resource := range req.GetResourceLogs() {
		for _, scope := range resource.GetScopeLogs() {
			records = append(records, scope.GetLogRecords()...)
		}
	}

	if len(records) == 0 {
		return nil
	}

	return records[len(records)-1]
}
