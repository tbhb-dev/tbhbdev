// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package telemetry

import (
	"bytes"
	"context"
	"fmt"
	"net/http"
	"os"
	"strings"
	"sync"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/exporters/otlp/otlplog/otlploghttp"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace"
	"go.opentelemetry.io/otel/propagation"
	"go.opentelemetry.io/otel/sdk/resource"
	"google.golang.org/protobuf/proto"

	otellog "go.opentelemetry.io/otel/log"
	sdklog "go.opentelemetry.io/otel/sdk/log"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	tracesvc "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	tracepb "go.opentelemetry.io/proto/otlp/trace/v1"
)

// flushTimeout is the total time both shutdowns share after a command ends.
const flushTimeout = 100 * time.Millisecond

// Exporter sends one span and one log record for each observed command run.
type Exporter struct {
	serviceName string
	settings    Settings
}

// NewExporter names the service and resolves its settings from the environment
// and settings files. A malformed endpoint disables export.
func NewExporter(serviceName string) Exporter {
	var opts Options

	settings, err := Resolve(opts)
	if err != nil {
		var disabled Exporter

		return disabled
	}

	return Exporter{settings: settings, serviceName: serviceName}
}

// ParentFromEnv returns ctx carrying the remote parent that TRACEPARENT and
// TRACESTATE name. Without a valid parent it returns ctx unchanged, so the run
// starts its own trace.
func ParentFromEnv(ctx context.Context) context.Context {
	return propagation.TraceContext{}.Extract(ctx, propagation.MapCarrier{
		"traceparent": os.Getenv("TRACEPARENT"),
		"tracestate":  os.Getenv("TRACESTATE"),
	})
}

// Observe runs the command and returns its exit status unchanged. When the
// settings allow it, the run is exported as a span and a log record that share
// trace and span IDs. Export failures and stalls never change the result.
func (e Exporter) Observe(ctx context.Context, name string, run func(context.Context) int) int {
	if e.settings.Disabled || e.settings.Endpoint == "" || !e.settings.Allowed {
		return run(ctx)
	}

	traces, logs, err := e.providers(ctx)
	if err != nil {
		return run(ctx)
	}

	tracer := traces.Tracer(e.serviceName)
	if tracer == nil {
		return run(ctx)
	}

	runCtx, span := tracer.Start(ctx, "command "+name)
	start := time.Now()
	status := run(runCtx)
	attrs := []attribute.KeyValue{
		attribute.String("tbhbdev.command", name),
		attribute.Int("tbhbdev.exit_status", status),
		attribute.Int64("tbhbdev.duration_ms", time.Since(start).Milliseconds()),
	}

	span.SetAttributes(attrs...)

	if status != 0 {
		span.SetStatus(codes.Error, "")
	}

	span.End()

	var record otellog.Record

	record.SetTimestamp(time.Now())
	record.SetBody(attribute.StringValue("command " + name))
	record.SetSeverity(otellog.SeverityInfo)

	record.AddAttributes(attrs...)

	logs.Logger(e.serviceName).Emit(runCtx, record)
	flush(ctx, traces.Shutdown, logs.Shutdown)

	return status
}

func (e Exporter) providers(ctx context.Context) (*sdktrace.TracerProvider, *sdklog.LoggerProvider, error) {
	res := resource.NewSchemaless(attribute.String("service.name", e.serviceName))

	traceExp, err := otlptrace.New(ctx, traceClient{url: e.signalURL("/v1/traces")})
	if err != nil {
		return nil, nil, fmt.Errorf("create exporter: %w", err)
	}

	logExp, err := otlploghttp.New(
		ctx,
		otlploghttp.WithEndpointURL(e.signalURL("/v1/logs")),
		otlploghttp.WithRetry(
			otlploghttp.RetryConfig{Enabled: false, InitialInterval: 0, MaxInterval: 0, MaxElapsedTime: 0},
		),
	)
	if err != nil {
		return nil, nil, fmt.Errorf("create exporter: %w", err)
	}

	return sdktrace.NewTracerProvider(sdktrace.WithResource(res), sdktrace.WithBatcher(traceExp)),
		sdklog.NewLoggerProvider(sdklog.WithResource(res), sdklog.WithProcessor(sdklog.NewBatchProcessor(logExp))),
		nil
}

// traceClient posts spans to the collector as OTLP protobuf over HTTP.
type traceClient struct{ url string }

func (traceClient) Start(context.Context) error { return nil }
func (traceClient) Stop(context.Context) error  { return nil }

// UploadTraces drops failed sends so the batch processor keeps the process error handler quiet.
func (c traceClient) UploadTraces(ctx context.Context, spans []*tracepb.ResourceSpans) error {
	body, encodeErr := proto.Marshal(&tracesvc.ExportTraceServiceRequest{ResourceSpans: spans})
	if encodeErr == nil {
		req, requestErr := http.NewRequestWithContext(ctx, http.MethodPost, c.url, bytes.NewReader(body))
		if requestErr == nil {
			req.Header.Set("Content-Type", "application/x-protobuf")

			resp, err := http.DefaultClient.Do(req)
			if err == nil {
				discardExportError(resp.Body.Close())
			}
		}
	}

	return nil
}

// discardExportError keeps best-effort export failures out of the command's streams.
func discardExportError(error) {}

// signalURL appends the OTLP path for a signal to the endpoint, which names only the collector.
func (e Exporter) signalURL(path string) string {
	return strings.TrimSuffix(e.settings.Endpoint, "/") + path
}

// flush runs the shutdowns at the same time and returns when they finish or
// the timeout passes, whichever comes first. The context is detached so an
// interrupted command still gets to send what it recorded.
func flush(ctx context.Context, shutdowns ...func(context.Context) error) {
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), flushTimeout)
	defer cancel()

	var group sync.WaitGroup

	for _, shutdown := range shutdowns {
		group.Go(func() { discardExportError(shutdown(ctx)) })
	}

	done := make(chan struct{})

	go func() {
		group.Wait()
		close(done)
	}()

	select {
	case <-done:
	case <-ctx.Done():
	}
}
