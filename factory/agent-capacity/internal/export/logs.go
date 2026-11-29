// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package export

import (
	"context"
	"fmt"
	"os"

	"go.opentelemetry.io/otel/exporters/otlp/otlplog/otlploggrpc"
	"go.opentelemetry.io/otel/exporters/otlp/otlplog/otlploghttp"

	sdklog "go.opentelemetry.io/otel/sdk/log"
)

// NewLogProvider sends log records with the same resource and standard OpenTelemetry
// environment configuration as NewProvider. The batch processor flushes on Shutdown.
func NewLogProvider(ctx context.Context) (*sdklog.LoggerProvider, error) {
	res, err := newResource(ctx)
	if err != nil {
		return nil, err
	}

	exporter, err := newLogExporter(ctx)
	if err != nil {
		return nil, fmt.Errorf("create log exporter: %w", err)
	}

	return sdklog.NewLoggerProvider(
		sdklog.WithResource(res),
		sdklog.WithProcessor(sdklog.NewBatchProcessor(exporter)),
	), nil
}

//nolint:ireturn,wrapcheck // Both SDK transports implement Exporter. NewLogProvider wraps setup errors.
func newLogExporter(ctx context.Context) (sdklog.Exporter, error) {
	protocol := os.Getenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL")
	if protocol == "" {
		protocol = os.Getenv("OTEL_EXPORTER_OTLP_PROTOCOL")
	}

	if protocol == "grpc" {
		return otlploggrpc.New(ctx)
	}

	if protocol != "" && protocol != "http/protobuf" {
		return nil, ErrProtocol
	}

	return otlploghttp.New(ctx)
}
