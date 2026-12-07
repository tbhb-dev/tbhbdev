// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package telemetry

import (
	"bytes"
	"context"
	"net/http"
	"net/url"
	"sync"
	"time"

	"github.com/go-logr/logr"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/codes"
	"go.opentelemetry.io/otel/exporters/otlp/otlptrace"
	"go.opentelemetry.io/otel/log"
	"go.opentelemetry.io/otel/sdk/resource"
	"go.opentelemetry.io/otel/trace"
	"google.golang.org/protobuf/proto"

	sdklog "go.opentelemetry.io/otel/sdk/log"
	sdktrace "go.opentelemetry.io/otel/sdk/trace"
	logexport "go.opentelemetry.io/proto/otlp/collector/logs/v1"
	traceexport "go.opentelemetry.io/proto/otlp/collector/trace/v1"
	commonpb "go.opentelemetry.io/proto/otlp/common/v1"
	logpb "go.opentelemetry.io/proto/otlp/logs/v1"
	resourcepb "go.opentelemetry.io/proto/otlp/resource/v1"
	tracepb "go.opentelemetry.io/proto/otlp/trace/v1"
)

const (
	serviceName   = "tbhbdev-next"
	exportTimeout = 250 * time.Millisecond
	attributeCap  = 3
	batchCapacity = 2
)

// ObserveInvocation runs a registered command or a fixed root or unknown label,
// then flushes a correlated log and span when the destination is allowed.
func ObserveInvocation(ctx context.Context, command string, invoke func(context.Context) int) int {
	var options Options

	settings, err := Resolve(options)
	if err != nil || !settings.Allowed {
		return invoke(ctx)
	}

	//nolint:errcheck // Resolve already validated the URL.
	endpoint, _ := parseHTTPURL(settings.Endpoint)
	writer := otlpWriter{
		endpoint: endpoint,
		//nolint:exhaustruct_v5 // Use standard HTTP defaults with direct transport and no redirects.
		client: &http.Client{
			Transport:     &http.Transport{DisableKeepAlives: true},
			Timeout:       exportTimeout,
			CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
		},
	}

	// SDK and collector diagnostics must stay out of command output.
	otel.SetLogger(logr.Discard())
	otel.SetErrorHandler(otel.ErrorHandlerFunc(func(error) {}))

	//nolint:errcheck // The client starts without network I/O and returns nil.
	traceExporter, _ := otlptrace.New(ctx, writer)
	tracer := sdktrace.NewTracerProvider(
		sdktrace.WithResource(resource.Empty()),
		sdktrace.WithSampler(sdktrace.AlwaysSample()),
		sdktrace.WithRawSpanLimits(
			//nolint:exhaustruct_v5 // The invocation span has no events or links.
			sdktrace.SpanLimits{AttributeValueLengthLimit: -1, AttributeCountLimit: attributeCap},
		),
		sdktrace.WithBatcher(traceExporter,
			sdktrace.WithMaxQueueSize(batchCapacity),
			sdktrace.WithMaxExportBatchSize(batchCapacity),
			sdktrace.WithBatchTimeout(time.Hour),
			sdktrace.WithExportTimeout(exportTimeout),
		),
	)
	logger := sdklog.NewLoggerProvider(
		sdklog.WithResource(resource.Empty()),
		sdklog.WithAttributeCountLimit(attributeCap),
		sdklog.WithAttributeValueLengthLimit(-1),
		sdklog.WithProcessor(sdklog.NewBatchProcessor(logExporter{writer},
			sdklog.WithMaxQueueSize(batchCapacity),
			sdklog.WithExportMaxBatchSize(batchCapacity),
			sdklog.WithExportInterval(time.Hour),
			sdklog.WithExportTimeout(exportTimeout),
		)),
	)

	start := time.Now()
	ctx, span := tracer.Tracer(serviceName).Start(ctx, command, trace.WithNewRoot(), trace.WithTimestamp(start))
	// Propagate IDs while keeping the invocation record writable only here.
	code := invoke(trace.ContextWithSpanContext(ctx, span.SpanContext()))
	duration := time.Since(start)
	end := start.Add(duration)
	status, severity := codes.Ok, log.SeverityInfo

	if code != 0 {
		status, severity = codes.Error, log.SeverityError
	}

	attrs := []attribute.KeyValue{
		attribute.String("command", command),
		attribute.Int("exit_code", code),
		attribute.Int64("duration_ns", duration.Nanoseconds()),
	}
	span.SetAttributes(attrs...)
	span.SetStatus(status, "")
	span.End(trace.WithTimestamp(end))

	var record log.Record

	record.SetBody(attribute.StringValue("command invocation"))
	record.SetTimestamp(end)
	record.SetSeverity(severity)
	record.AddAttributes(attrs...)
	logger.Logger(serviceName).Emit(ctx, record)

	flush, cancel := context.WithTimeout(context.WithoutCancel(ctx), exportTimeout)
	defer cancel()

	var pending sync.WaitGroup

	for _, shutdown := range []func(context.Context) error{tracer.Shutdown, logger.Shutdown} {
		pending.Go(func() {
			//nolint:errcheck // Export is best-effort and independent of command status.
			_ = shutdown(flush)
		})
	}

	pending.Wait()

	return code
}

type otlpWriter struct {
	endpoint *url.URL
	client   *http.Client
}

func (otlpWriter) Start(context.Context) error { return nil }
func (otlpWriter) Stop(context.Context) error  { return nil }

func (w otlpWriter) UploadTraces(ctx context.Context, groups []*tracepb.ResourceSpans) error {
	for _, group := range groups {
		// Provider resources may include attributes from the environment.
		group.Resource, group.SchemaUrl = invocationResource(), ""
	}

	w.send(ctx, "traces", &traceexport.ExportTraceServiceRequest{ResourceSpans: groups})

	return nil
}

func (w otlpWriter) send(ctx context.Context, signal string, records proto.Message) {
	body, err := proto.Marshal(records)
	if err != nil {
		return
	}

	endpoint := w.endpoint.JoinPath("v1", signal)

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint.String(), bytes.NewReader(body))
	if err != nil {
		return
	}

	req.Header.Set("Content-Type", "application/x-protobuf")

	resp, err := w.client.Do(req)
	if err == nil {
		//nolint:errcheck // The invocation does not use the collector response.
		_ = resp.Body.Close()
	}
}

type logExporter struct{ otlpWriter }

func (logExporter) ForceFlush(context.Context) error { return nil }
func (logExporter) Shutdown(context.Context) error   { return nil }

//nolint:exhaustruct_v5,gosec // OTLP fields are optional and the SDK supplies valid severity and time values.
func (w logExporter) Export(ctx context.Context, records []sdklog.Record) error {
	scope := &logpb.ScopeLogs{Scope: &commonpb.InstrumentationScope{Name: serviceName}}

	for i := range records {
		record := &records[i]
		traceID, spanID := record.TraceID(), record.SpanID()
		wire := &logpb.LogRecord{
			TimeUnixNano:   uint64(record.Timestamp().UnixNano()),
			SeverityNumber: logpb.SeverityNumber(record.Severity()),
			Body:           stringValue(record.Body().AsString()),
			TraceId:        traceID[:],
			SpanId:         spanID[:],
		}
		record.WalkAttributes(func(attr attribute.KeyValue) bool {
			switch attr.Key {
			case "command":
				value := stringValue(attr.Value.AsString())
				wire.Attributes = append(wire.Attributes, &commonpb.KeyValue{Key: string(attr.Key), Value: value})
			case "exit_code", "duration_ns":
				value := &commonpb.AnyValue{Value: &commonpb.AnyValue_IntValue{IntValue: attr.Value.AsInt64()}}
				wire.Attributes = append(wire.Attributes, &commonpb.KeyValue{Key: string(attr.Key), Value: value})
			}

			return true
		})

		scope.LogRecords = append(scope.LogRecords, wire)
	}

	w.send(ctx, "logs", &logexport.ExportLogsServiceRequest{ResourceLogs: []*logpb.ResourceLogs{{
		Resource: invocationResource(), ScopeLogs: []*logpb.ScopeLogs{scope},
	}}})

	return nil
}

//nolint:exhaustruct_v5 // Only the fixed service name is exported.
func invocationResource() *resourcepb.Resource {
	return &resourcepb.Resource{
		Attributes: []*commonpb.KeyValue{{Key: "service.name", Value: stringValue(serviceName)}},
	}
}

func stringValue(value string) *commonpb.AnyValue {
	return &commonpb.AnyValue{Value: &commonpb.AnyValue_StringValue{StringValue: value}}
}
