// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"

	"google.golang.org/protobuf/proto"

	collectorlogs "go.opentelemetry.io/proto/otlp/collector/logs/v1"
	collectortrace "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	commonpb "go.opentelemetry.io/proto/otlp/common/v1"
	tracepb "go.opentelemetry.io/proto/otlp/trace/v1"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cli"
)

const (
	badFlagArg  = "--does-not-exist"
	hookCommand = "hook"
	sentinel    = "private-invocation-sentinel"
	unknown     = "unknown"
)

type invocationResult struct {
	stdout, stderr string
	code           int
}

func runInvocation(t *testing.T, args ...string) invocationResult {
	t.Helper()

	var stdout, stderr bytes.Buffer

	commands := map[string]cli.Command{hookCommand: func(_ context.Context, inv cli.Invocation) int {
		_, copyErr := io.Copy(inv.Stdout, inv.Stdin)
		_, writeErr := io.WriteString(inv.Stderr, inv.Args[0])

		if copyErr != nil || writeErr != nil {
			t.Fatalf("write command streams: %v, %v", copyErr, writeErr)
		}

		return 2
	}}

	code := cli.Run(t.Context(), cli.Invocation{
		Args: args, Stdin: strings.NewReader(sentinel), Stdout: &stdout, Stderr: &stderr,
	}, commands)

	return invocationResult{stdout.String(), stderr.String(), code}
}

type exportRequest struct {
	path string
	body []byte
}

func invocationReceiver(t *testing.T, stalled bool) (string, <-chan exportRequest) {
	t.Helper()

	requests := make(chan exportRequest, 4)
	receiver := httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, req *http.Request) {
		body, err := io.ReadAll(req.Body)
		if err != nil {
			t.Error(err)

			return
		}

		requests <- exportRequest{path: req.URL.Path, body: body}

		if stalled {
			<-req.Context().Done()
		}

		response.Header().Set("Content-Type", "application/x-protobuf")
	}))
	t.Cleanup(receiver.Close)
	t.Cleanup(receiver.CloseClientConnections)

	t.Setenv("TBHB_TELEMETRY_ALLOW_HOSTS", "allowed.invalid")
	t.Setenv("OTEL_RESOURCE_ATTRIBUTES", "private="+sentinel)
	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", receiver.URL+"/wrong")
	t.Setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", receiver.URL+"/wrong")

	return receiver.URL + "/collector", requests
}

func TestInvocationTelemetry(t *testing.T) {
	hookArgs := []string{hookCommand, sentinel}
	hookResult := invocationResult{sentinel, sentinel, 2}
	unknownResult := invocationResult{"", "unknown command \"" + sentinel + "\"\n", 1}

	for _, test := range []struct {
		name, command, endpoint string
		args                    []string
		want                    invocationResult
		disabled, stalled       bool
	}{
		{"healthy", hookCommand, "", hookArgs, hookResult, false, false},
		{"off", "", "", hookArgs, hookResult, true, false},
		{"denied", "", "http://denied.invalid", hookArgs, hookResult, false, false},
		{"stalled", hookCommand, "", hookArgs, hookResult, false, true},
		{"root", "root", "", []string{"--version"}, invocationResult{"tbhbdev-next dev\n", "", 0}, false, false},
		{unknown, unknown, "", []string{sentinel}, unknownResult, false, false},
	} {
		t.Run(test.name, func(t *testing.T) {
			endpoint, requests := invocationReceiver(t, test.stalled)
			if test.endpoint != "" {
				endpoint = test.endpoint
			}

			t.Setenv("OTEL_SDK_DISABLED", strconv.FormatBool(test.disabled))
			t.Setenv("OTEL_EXPORTER_OTLP_ENDPOINT", endpoint)

			start := time.Now()
			got := runInvocation(t, test.args...)

			if got != test.want {
				t.Fatalf("invocation = %+v, want %+v", got, test.want)
			}

			if test.stalled && time.Since(start) >= 2*time.Second {
				t.Errorf("stalled export took %s", time.Since(start))
			}

			if test.command != "" {
				assertInvocationRecords(t, requests, test.command, test.want.code)
			} else if len(requests) != 0 {
				t.Fatalf("%s export sent %d requests", test.name, len(requests))
			}
		})
	}
}

func assertInvocationRecords(t *testing.T, requests <-chan exportRequest, command string, code int) {
	t.Helper()

	if len(requests) != 2 {
		t.Fatalf("received %d OTLP requests, want 2", len(requests))
	}

	bodies := make(map[string][]byte)

	for range 2 {
		req := <-requests
		if bytes.Contains(req.body, []byte(sentinel)) {
			t.Errorf("private input reached %s", req.path)
		}

		bodies[req.path] = req.body
	}

	var logs collectorlogs.ExportLogsServiceRequest

	var traces collectortrace.ExportTraceServiceRequest

	logErr := proto.Unmarshal(bodies["/collector/v1/logs"], &logs)
	traceErr := proto.Unmarshal(bodies["/collector/v1/traces"], &traces)

	if logErr != nil || traceErr != nil || len(logs.GetResourceLogs()) != 1 || len(traces.GetResourceSpans()) != 1 {
		t.Fatalf("expected one log and one trace resource, decode errors: %v, %v", logErr, traceErr)
	}

	record := logs.GetResourceLogs()[0].GetScopeLogs()[0].GetLogRecords()[0]
	span := traces.GetResourceSpans()[0].GetScopeSpans()[0].GetSpans()[0]
	assertInvocationIDs(t, record.GetTraceId(), record.GetSpanId(), span.GetTraceId(), span.GetSpanId())

	status := tracepb.Status_STATUS_CODE_OK
	if code != 0 {
		status = tracepb.Status_STATUS_CODE_ERROR
	}

	end, start := span.GetEndTimeUnixNano(), span.GetStartTimeUnixNano()
	if end <= start || record.GetTimeUnixNano() != end || span.GetStatus().GetCode() != status {
		t.Fatalf("invalid invocation timing or status: %v, log time %d", span, record.GetTimeUnixNano())
	}

	//nolint:gosec // The span lasts less than the test deadline.
	duration := int64(end - start)
	assertInvocationAttributes(t, record.GetAttributes(), command, code, duration)
	assertInvocationAttributes(t, span.GetAttributes(), command, code, duration)
}

func assertInvocationIDs(t *testing.T, logTrace, logSpan, traceID, spanID []byte) {
	t.Helper()

	if len(traceID) != 16 || len(spanID) != 8 || !bytes.Equal(logTrace, traceID) || !bytes.Equal(logSpan, spanID) {
		t.Fatalf("unlinked log and span: %x/%x, %x/%x", logTrace, logSpan, traceID, spanID)
	}
}

func assertInvocationAttributes(t *testing.T, attrs []*commonpb.KeyValue, command string, code int, duration int64) {
	t.Helper()

	values := make(map[string]*commonpb.AnyValue, len(attrs))
	for _, attr := range attrs {
		values[attr.GetKey()] = attr.GetValue()
	}

	if len(values) != 3 || values["command"].GetStringValue() != command ||
		values["exit_code"].GetIntValue() != int64(code) || values["duration_ns"].GetIntValue() != duration {
		t.Errorf("invocation attributes = %v", attrs)
	}
}

func TestRootFailures(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name string
		want string
		args []string
		code int
		stop bool
	}{
		{name: "canceled", args: []string{"--version", "--json"}, code: 2, want: "context canceled\n", stop: true},
		{
			name: "invalid flag",
			args: []string{badFlagArg},
			code: 1,
			want: "flag provided but not defined: -does-not-exist\n",
			stop: false,
		},
		{
			name: "unknown command before flag parsing",
			args: []string{unknown, badFlagArg},
			code: 1,
			want: "unknown command \"unknown\"\n",
			stop: false,
		},
	}

	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			ctx := t.Context()
			if test.stop {
				interrupted, cancel := context.WithCancel(ctx)
				cancel()

				ctx = interrupted
			}

			var stdout, stderr bytes.Buffer

			inv := cli.Invocation{
				Args:   test.args,
				Stdin:  strings.NewReader(""),
				Stdout: &stdout,
				Stderr: &stderr,
			}

			code := cli.Run(ctx, inv, nil)
			if code != test.code || stdout.Len() != 0 || stderr.String() != test.want {
				t.Errorf("exit = %d, stdout = %q, stderr = %q; want exit %d and stderr %q",
					code, &stdout, &stderr, test.code, test.want,
				)
			}
		})
	}
}

func TestCommandDispatchBeforeParsing(t *testing.T) {
	t.Parallel()

	var gotArgs []string

	var gotStdin string

	commands := map[string]cli.Command{
		hookCommand: func(_ context.Context, inv cli.Invocation) int {
			gotArgs = inv.Args

			data, err := io.ReadAll(inv.Stdin)
			if err != nil {
				t.Fatal(err)
			}

			gotStdin = string(data)

			_, writeErr := io.WriteString(inv.Stdout, "ok\n")
			if writeErr != nil {
				t.Fatal(writeErr)
			}

			return 2
		},
	}

	var stdout, stderr bytes.Buffer

	inv := cli.Invocation{
		Args:   []string{hookCommand, "--help", badFlagArg, "--", "arg1"},
		Stdin:  strings.NewReader("fixed-input"),
		Stdout: &stdout,
		Stderr: &stderr,
	}

	code := cli.Run(t.Context(), inv, commands)
	if code != 2 {
		t.Fatalf("exit = %d, want 2 (stderr=%q)", code, stderr.String())
	}

	if stdout.String() != "ok\n" || stderr.Len() != 0 {
		t.Errorf("stdout = %q, stderr = %q; want stdout %q and empty stderr", stdout.String(), stderr.String(), "ok\n")
	}

	if gotStdin != "fixed-input" {
		t.Errorf("stdin = %q, want %q", gotStdin, "fixed-input")
	}

	wantArgs := []string{"--help", badFlagArg, "--", "arg1"}
	if len(gotArgs) != len(wantArgs) {
		t.Fatalf("args = %q, want %q", gotArgs, wantArgs)
	}

	for i := range wantArgs {
		if gotArgs[i] != wantArgs[i] {
			t.Errorf("args[%d] = %q, want %q", i, gotArgs[i], wantArgs[i])
		}
	}
}
