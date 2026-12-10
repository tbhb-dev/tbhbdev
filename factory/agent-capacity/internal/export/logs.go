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

// NewLogProvider sends log records with the same resource and transport options as NewProvider.
// The batch processor flushes on Shutdown.
func NewLogProvider(ctx context.Context, options Options) (*sdklog.LoggerProvider, error) {
	res, err := newResource(ctx)
	if err != nil {
		return nil, err
	}

	var exporter sdklog.Exporter

	switch options.Protocol {
	case "grpc":
		exporter, err = otlploggrpc.New(ctx)
	case "", "http/protobuf":
		exporter, err = otlploghttp.New(ctx)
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
