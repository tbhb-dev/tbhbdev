// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package telemetry exports one span and one log record for each observed command run.
package telemetry

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"net/http"
	"os"
	"strings"
	"sync"
	"time"

	"go.opentelemetry.io/otel"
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
	sharedtelemetry "go.tbhb.dev/tbhbdev/factory/support/telemetry"
)

const (
	serviceName = "tbhbdev-next"

	// flushTimeout is the total time both shutdowns share after a command ends.
	flushTimeout = 100 * time.Millisecond
)

// Exporter sends one span and one log record for each observed command run.
type Exporter struct {
	Settings sharedtelemetry.Settings
	// FlushTimeout bounds how long Observe waits for the endpoint after the command ends.
	FlushTimeout time.Duration
}

// NewExporter resolves the settings from the environment and the settings
// files. A malformed endpoint leaves the zero settings, which export nothing.
func NewExporter() Exporter {
	var settings sharedtelemetry.Settings

	resolved, err := sharedtelemetry.Resolve(sharedtelemetry.Options{Getenv: nil, HomeDir: nil, ManagedPath: ""})
	if err == nil {
		settings = resolved
	}

	return Exporter{Settings: settings, FlushTimeout: flushTimeout}
}

// ParentFromEnv returns ctx carrying the remote parent that TRACEPARENT and
// TRACESTATE name. Without a valid parent it returns ctx unchanged, so the run
// starts its own trace. A nil getenv reads the process environment.
func ParentFromEnv(ctx context.Context, getenv func(string) string) context.Context {
	if getenv == nil {
		getenv = os.Getenv
	}

	return propagation.TraceContext{}.Extract(ctx, propagation.MapCarrier{
		"traceparent": getenv("TRACEPARENT"),
		"tracestate":  getenv("TRACESTATE"),
	})
}

// Observe runs the command and returns its exit status unchanged. When the
// settings allow it, the run is exported as a span and a log record that share
// trace and span IDs. Export failures and stalls never change the result.
func (e Exporter) Observe(ctx context.Context, name string, run func(context.Context) int) int {
	if e.Settings.Disabled || e.Settings.Endpoint == "" || !e.Settings.Allowed {
		return run(ctx)
	}

	traces, logs, err := e.providers(ctx)
	if err != nil {
		return run(ctx)
	}

	tracer := traces.Tracer(serviceName)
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

	logs.Logger(serviceName).Emit(runCtx, record)
	flush(ctx, e.FlushTimeout, traces.Shutdown, logs.Shutdown)

	return status
}

func (e Exporter) providers(ctx context.Context) (*sdktrace.TracerProvider, *sdklog.LoggerProvider, error) {
	// A failing endpoint must not write to the command's streams.
	otel.SetErrorHandler(otel.ErrorHandlerFunc(func(error) {}))

	res := resource.NewSchemaless(attribute.String("service.name", serviceName))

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

func (c traceClient) UploadTraces(ctx context.Context, spans []*tracepb.ResourceSpans) error {
	body, err := proto.Marshal(&tracesvc.ExportTraceServiceRequest{ResourceSpans: spans})
	if err != nil {
		return fmt.Errorf("encode spans: %w", err)
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, c.url, bytes.NewReader(body))
	if err != nil {
		return fmt.Errorf("build request: %w", err)
	}

	req.Header.Set("Content-Type", "application/x-protobuf")

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		return fmt.Errorf("send spans: %w", err)
	}

	return errors.Join(resp.Body.Close())
}

// signalURL appends the OTLP path for a signal to the endpoint, which names only the collector.
func (e Exporter) signalURL(path string) string {
	return strings.TrimSuffix(e.Settings.Endpoint, "/") + path
}

// flush runs the shutdowns at the same time and returns when they finish or
// the timeout passes, whichever comes first. The context is detached so an
// interrupted command still gets to send what it recorded.
func flush(ctx context.Context, timeout time.Duration, shutdowns ...func(context.Context) error) {
	ctx, cancel := context.WithTimeout(context.WithoutCancel(ctx), timeout)
	defer cancel()

	var group sync.WaitGroup

	for _, shutdown := range shutdowns {
		group.Go(func() { otel.Handle(shutdown(ctx)) })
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
