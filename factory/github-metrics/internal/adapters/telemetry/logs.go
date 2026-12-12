// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package telemetry

import (
	"context"
	"fmt"
	"log/slog"
	"net/url"

	"go.opentelemetry.io/contrib/bridges/otelslog"
	"go.opentelemetry.io/otel"
	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/otlp/otlplog/otlploghttp"
	"go.opentelemetry.io/otel/sdk/resource"

	sdklog "go.opentelemetry.io/otel/sdk/log"
)

// NewLogger tees each record to the handler and, when export is enabled, to
// the collector as an OTLP log. The record carries the trace and span IDs of
// its context. The shutdown flushes the batch, and a collector outage drops
// the records it can't send; the handler still has them.
func NewLogger(
	ctx context.Context,
	serviceName, version string,
	settings Settings,
	handler slog.Handler,
) (*slog.Logger, func(context.Context) error, error) {
	if !settings.Enabled {
		return slog.New(handler), func(context.Context) error { return nil }, nil
	}

	otel.SetErrorHandler(otel.ErrorHandlerFunc(func(error) {}))
	discard(otel.SetLogger)

	endpoint, err := url.JoinPath(settings.Endpoint, "v1", "logs")
	if err != nil {
		return nil, nil, fmt.Errorf("build log endpoint: %w", err)
	}

	client, err := newHTTPClient()
	if err != nil {
		return nil, nil, err
	}

	exporter, err := otlploghttp.New(ctx,
		otlploghttp.WithEndpointURL(endpoint),
		otlploghttp.WithHTTPClient(client),
		otlploghttp.WithRetry(
			otlploghttp.RetryConfig{Enabled: false, InitialInterval: 0, MaxInterval: 0, MaxElapsedTime: 0},
		),
	)
	if err != nil {
		return nil, nil, fmt.Errorf("create log exporter: %w", err)
	}

	provider := sdklog.NewLoggerProvider(
		sdklog.WithProcessor(sdklog.NewBatchProcessor(exporter)),
		sdklog.WithResource(resource.NewSchemaless(
			attribute.String("service.name", serviceName),
			attribute.String("service.version", version),
		)),
	)

	tee := slog.NewMultiHandler(handler, otelslog.NewHandler(serviceName, otelslog.WithLoggerProvider(provider)))

	return slog.New(tee), provider.Shutdown, nil
}

// discard hands set the zero value of its argument type. The zero logr.Logger
// drops every record, and taking it from SetLogger keeps the logr module out
// of this module's direct dependencies.
func discard[T any](set func(T)) {
	var zero T
	set(zero)
}
