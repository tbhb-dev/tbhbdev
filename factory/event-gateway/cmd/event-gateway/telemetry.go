// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"log/slog"
	"net/http"
	"regexp"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/metric"
	"go.opentelemetry.io/otel/trace"

	metricnoop "go.opentelemetry.io/otel/metric/noop"
	tracenoop "go.opentelemetry.io/otel/trace/noop"
)

const (
	serviceName      = "event-gateway"
	logFieldCap      = 64
	outcomeAccepted  = "accepted"
	outcomeDuplicate = "duplicate"
	outcomeRejected  = "rejected"
)

// nonPrintable matches what a header value may carry that a log line must not.
var nonPrintable = regexp.MustCompile(`[^\x20-\x7e]`)

// telemetry carries the logger, tracer and counters the gateway records to.
// The caller supplies the providers, so nothing here reads the environment.
// A nil provider falls back to a no-op one.
type telemetry struct {
	logger *slog.Logger
	tracer trace.Tracer
	ingest metric.Int64Counter

	// parked counts successful park publishes. Failed publishes increment parkFailed instead.
	parked metric.Int64Counter
	// parkFailed counts failed park publishes, which do not increment parked.
	parkFailed metric.Int64Counter
}

func newTelemetry(handler slog.Handler, tracer trace.TracerProvider, meter metric.MeterProvider) telemetry {
	if tracer == nil {
		tracer = tracenoop.NewTracerProvider()
	}

	if meter == nil {
		meter = metricnoop.NewMeterProvider()
	}

	signals := meter.Meter(serviceName)
	//nolint:errcheck // The counter names are valid, fixed instrument names.
	ingest, _ := signals.Int64Counter("event_gateway_ingest_total")
	//nolint:errcheck // The counter name is a valid, fixed instrument name.
	parked, _ := signals.Int64Counter("event_gateway_parked_total")
	//nolint:errcheck // The counter name is a valid, fixed instrument name.
	parkFailed, _ := signals.Int64Counter("event_gateway_park_publish_failed_total")

	return telemetry{
		logger:     slog.New(handler),
		tracer:     tracer.Tracer(serviceName),
		ingest:     ingest,
		parked:     parked,
		parkFailed: parkFailed,
	}
}

func (t telemetry) record(ctx context.Context, span trace.Span, event string, status int) {
	attrs := []attribute.KeyValue{
		attribute.String("event", event),
		attribute.Int("http.response.status_code", status),
	}
	span.SetAttributes(attrs...)
	t.ingest.Add(ctx, 1, metric.WithAttributes(attrs...))
}

// logWebhook writes one line per POST to a webhook route: the provider, event
// and delivery ID from the request, and what became of it. It never logs the
// payload or the signature.
func (t telemetry) logWebhook(ctx context.Context, result ingestResult) {
	level, outcome, reason := slog.LevelInfo, outcomeAccepted, ""

	switch {
	case result.status != http.StatusAccepted:
		level, reason = rejectLog(result.status)
		outcome = outcomeRejected
	case result.duplicate:
		outcome = outcomeDuplicate
	}

	attrs := []slog.Attr{
		slog.String("provider", result.meta.Provider),
		slog.String("event", sanitizeLog(result.meta.Event)),
		slog.String("delivery", sanitizeLog(result.meta.Delivery)),
	}
	if result.meta.Repository != nil {
		attrs = append(attrs, slog.String("repository", sanitizeLog(*result.meta.Repository)))
	}

	attrs = append(attrs, slog.Int("status", result.status), slog.String("outcome", outcome))
	if reason != "" {
		attrs = append(attrs, slog.String("reason", reason))
	}

	t.logger.LogAttrs(ctx, level, "webhook received", attrs...)
}

// sanitizeLog caps a request-supplied value and replaces control and
// non-ASCII bytes, so a sender cannot forge or flood log lines.
func sanitizeLog(value string) string {
	return nonPrintable.ReplaceAllLiteralString(value[:min(len(value), logFieldCap)], "_")
}

func rejectLog(status int) (slog.Level, string) {
	switch status {
	case http.StatusUnauthorized:
		return slog.LevelInfo, "bad_signature"
	case http.StatusRequestEntityTooLarge:
		return slog.LevelInfo, "size_cap"
	case http.StatusConflict:
		return slog.LevelWarn, "body_conflict"
	case http.StatusServiceUnavailable:
		return slog.LevelError, "store_unavailable"
	default:
		return slog.LevelInfo, "bad_body"
	}
}

// logStarting records the listeners, store directory and enabled providers.
// It takes no secret and no collector URL, which can carry credentials.
func (t telemetry) logStarting(ctx context.Context, cfg *serveConfig, providers []string) {
	t.logger.InfoContext(
		ctx, "event gateway starting",
		"version", version, "listen", cfg.listen, "session_listen", cfg.wsListen, "read_listen", cfg.readListen,
		"store_dir", cfg.storeDir, "providers", providers,
	)
}
