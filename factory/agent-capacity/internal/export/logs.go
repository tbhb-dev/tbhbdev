// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package export

import (
	"context"
	"fmt"

	"go.opentelemetry.io/otel/exporters/otlp/otlplog/otlploggrpc"
	"go.opentelemetry.io/otel/exporters/otlp/otlplog/otlploghttp"

	sdklog "go.opentelemetry.io/otel/sdk/log"
)

// NewLogProvider sends log records with the same resource, transport options and shared endpoint as NewProvider.
// The batch processor flushes on Shutdown.
func NewLogProvider(ctx context.Context, options Options) (*sdklog.LoggerProvider, error) {
	res, err := newResource(ctx)
	if err != nil {
		return nil, err
	}

	protocol, endpoint, err := exporterConfig("logs", options)
	if err != nil {
		return nil, err
	}

	var exporter sdklog.Exporter

	switch protocol {
	case "grpc":
		exporter, err = otlploggrpc.New(ctx, endpointOption(endpoint, otlploggrpc.WithEndpointURL)...)
	case httpProtocol:
		exporter, err = otlploghttp.New(ctx, endpointOption(endpoint, otlploghttp.WithEndpointURL)...)
	default:
		err = ErrProtocol
	}

	if err != nil {
		return nil, fmt.Errorf("create log exporter: %w", err)
	}

	return sdklog.NewLoggerProvider(
		sdklog.WithResource(res),
		sdklog.WithProcessor(sdklog.NewBatchProcessor(exporter)),
	), nil
}
