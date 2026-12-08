// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"bytes"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"

	"google.golang.org/protobuf/proto"

	logspb "go.opentelemetry.io/proto/otlp/collector/logs/v1"
	tracepb "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	commonpb "go.opentelemetry.io/proto/otlp/common/v1"
)

const hookDenyStatus = 2

// collector keeps every body the exporters send, by request path.
type collector struct {
	bodies map[string][][]byte
	mu     sync.Mutex
}

func (c *collector) handle(response http.ResponseWriter, request *http.Request) {
	body, err := io.ReadAll(request.Body)
	if err != nil {
		response.WriteHeader(http.StatusBadRequest)

		return
	}

	c.mu.Lock()
	c.bodies[request.URL.Path] = append(c.bodies[request.URL.Path], body)
	c.mu.Unlock()
	response.WriteHeader(http.StatusOK)
}

func (c *collector) get(path string) [][]byte {
	c.mu.Lock()
	defer c.mu.Unlock()

	return c.bodies[path]
}

func intAttr(attrs []*commonpb.KeyValue, key string) (int64, bool) {
	for _, kv := range attrs {
		if kv.GetKey() == key {
			return kv.GetValue().GetIntValue(), true
		}
	}

	return 0, false
}

func stringAttr(attrs []*commonpb.KeyValue, key string) string {
	for _, kv := range attrs {
		if kv.GetKey() == key {
			return kv.GetValue().GetStringValue()
		}
	}

	return ""
}

func TestHookExportsSpanAndLog(t *testing.T) {
	t.Parallel()

	rel := os.Getenv("TBHBDEV_NEXT_E2E_BINARY")
	if rel == "" {
		t.Skip("TBHBDEV_NEXT_E2E_BINARY is not set")
	}

	recv := &collector{bodies: map[string][][]byte{}, mu: sync.Mutex{}}
	server := httptest.NewServer(http.HandlerFunc(recv.handle))
	t.Cleanup(server.Close)

	home := t.TempDir()

	var stdout, stderr bytes.Buffer

	cmd := exec.CommandContext(t.Context(), filepath.Join(os.Getenv("TEST_SRCDIR"), rel), "hook", "--", "arg")
	cmd.Env = []string{
		"HOME=" + home,
		"CLAUDE_CONFIG_DIR=" + home,
		"OTEL_EXPORTER_OTLP_ENDPOINT=" + server.URL,
		"TBHB_TELEMETRY_ALLOW_HOSTS=127.0.0.1",
	}
	cmd.Stdin = strings.NewReader("deny\n")
	cmd.Stdout, cmd.Stderr = &stdout, &stderr

	err := cmd.Run()
	if cmd.ProcessState == nil || cmd.ProcessState.ExitCode() != hookDenyStatus {
		t.Fatalf("exit = %v, want status %d", err, hookDenyStatus)
	}

	if want := `{"decision":"deny","args":["--","arg"]}` + "\n"; stdout.String() != want {
		t.Errorf("stdout = %q, want %q", stdout.String(), want)
	}

	if stderr.Len() != 0 {
		t.Errorf("stderr = %q, want empty", stderr.String())
	}

	spans, logs := collect(t, recv)

	if len(spans) != 1 || len(logs) != 1 {
		t.Fatalf("received %d spans and %d logs, want 1 and 1", len(spans), len(logs))
	}

	span, record := spans[0], logs[0]

	if len(span.spanID) != 8 || !bytes.Equal(span.spanID, record.spanID) {
		t.Errorf("span ID %x and log ID %x differ or are not 8 bytes", span.spanID, record.spanID)
	}

	if len(span.traceID) != 16 || !bytes.Equal(span.traceID, record.traceID) {
		t.Errorf("trace ID %x and log trace ID %x differ or are not 16 bytes", span.traceID, record.traceID)
	}

	for name, got := range map[string]signal{"span": span, "log": record} {
		if cmdName := stringAttr(got.attrs, "tbhbdev.command"); cmdName != "hook" {
			t.Errorf("%s command = %q, want hook", name, cmdName)
		}

		if status, ok := intAttr(got.attrs, "tbhbdev.exit_status"); !ok || status != hookDenyStatus {
			t.Errorf("%s exit status = %d (present %v), want %d", name, status, ok, hookDenyStatus)
		}
	}
}

// signal is the correlation data and attributes of one received span or log record.
type signal struct {
	traceID []byte
	spanID  []byte
	attrs   []*commonpb.KeyValue
}

func collect(t *testing.T, recv *collector) ([]signal, []signal) {
	t.Helper()

	spans, logs := make([]signal, 0, 1), make([]signal, 0, 1)

	for _, body := range recv.get("/v1/traces") {
		var req tracepb.ExportTraceServiceRequest

		err := proto.Unmarshal(body, &req)
		if err != nil {
			t.Fatalf("decode traces: %v", err)
		}

		for _, resource := range req.GetResourceSpans() {
			for _, scope := range resource.GetScopeSpans() {
				for _, span := range scope.GetSpans() {
					spans = append(spans, signal{span.GetTraceId(), span.GetSpanId(), span.GetAttributes()})
				}
			}
		}
	}

	for _, body := range recv.get("/v1/logs") {
		var req logspb.ExportLogsServiceRequest

		err := proto.Unmarshal(body, &req)
		if err != nil {
			t.Fatalf("decode logs: %v", err)
		}

		for _, resource := range req.GetResourceLogs() {
			for _, scope := range resource.GetScopeLogs() {
				for _, record := range scope.GetLogRecords() {
					logs = append(logs, signal{record.GetTraceId(), record.GetSpanId(), record.GetAttributes()})
				}
			}
		}
	}

	return spans, logs
}
