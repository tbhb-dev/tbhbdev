// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package export

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"net/url"
	"os"
	"strings"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetricgrpc"
	"go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetrichttp"
	"go.opentelemetry.io/otel/sdk/metric/metricdata"
	"go.opentelemetry.io/otel/sdk/resource"

	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
)

// ErrProtocol rejects protocols outside the SDK's OpenTelemetry Protocol (OTLP) transports.
var ErrProtocol = errors.New("unsupported OTLP protocol")

const httpProtocol = "http/protobuf"

// NewProvider uses the shared endpoint when the SDK has no configured endpoint.
// Selecting the two metric exporters directly avoids the `autoexport` trace, log,
// stdout and Prometheus dependencies. Exporters handle endpoints and headers.
// PeriodicReader handles OTEL_METRIC_EXPORT_INTERVAL and its timeout.
func NewProvider(ctx context.Context, sharedEndpoint string) (*sdkmetric.MeterProvider, error) {
	res, err := newResource(ctx)
	if err != nil {
		return nil, err
	}

	exporter, err := newExporter(ctx, sharedEndpoint)
	if err != nil {
		return nil, fmt.Errorf("create exporter: %w", err)
	}

	return sdkmetric.NewMeterProvider(
		sdkmetric.WithResource(res),
		sdkmetric.WithReader(sdkmetric.NewPeriodicReader(NonemptyExporter{Exporter: exporter})),
	), nil
}

func newResource(ctx context.Context) (*resource.Resource, error) {
	res, err := resource.New(ctx,
		resource.WithAttributes(attribute.String("service.name", "agent-capacity")),
		resource.WithFromEnv(),
	)
	if err != nil {
		return nil, fmt.Errorf("create resource: %w", err)
	}

	return res, nil
}

// NonemptyExporter suppresses export requests when there are no metric points.
// This lets a service with no sources run without sending empty snapshots.
type NonemptyExporter struct {
	sdkmetric.Exporter
}

// Export skips empty collections and delegates other snapshots to the SDK.
//
//nolint:wrapcheck // Preserve the SDK error for its error handler.
func (e NonemptyExporter) Export(ctx context.Context, data *metricdata.ResourceMetrics) error {
	if len(data.ScopeMetrics) == 0 {
		return nil
	}

	return e.Exporter.Export(ctx, data)
}

//nolint:ireturn,wrapcheck // Both SDK transports implement Exporter. NewProvider wraps setup errors.
func newExporter(ctx context.Context, sharedEndpoint string) (sdkmetric.Exporter, error) {
	protocol, endpoint, err := exporterConfig("metrics", sharedEndpoint)
	if err != nil {
		return nil, err
	}

	switch protocol {
	case "grpc":
		return otlpmetricgrpc.New(ctx, endpointOption(endpoint, otlpmetricgrpc.WithEndpointURL)...)
	case httpProtocol:
		return otlpmetrichttp.New(ctx, endpointOption(endpoint, otlpmetrichttp.WithEndpointURL)...)
	default:
		return nil, ErrProtocol
	}
}

func exporterConfig(signal, sharedEndpoint string) (string, string, error) {
	const prefix = "OTEL_EXPORTER_OTLP_"

	signalPrefix := prefix + strings.ToUpper(signal) + "_"
	protocol := cmp.Or(os.Getenv(signalPrefix+"PROTOCOL"), os.Getenv(prefix+"PROTOCOL"), httpProtocol)

	// Leave configured endpoints with the SDK so it retains its per-signal URL semantics.
	if cmp.Or(os.Getenv(signalPrefix+"ENDPOINT"), os.Getenv(prefix+"ENDPOINT")) != "" {
		return protocol, "", nil
	}

	if sharedEndpoint != "" && protocol == httpProtocol {
		endpoint, err := url.JoinPath(sharedEndpoint, "v1", signal)
		if err != nil {
			return "", "", fmt.Errorf("join shared endpoint path: %w", err)
		}

		return protocol, endpoint, nil
	}

	return protocol, sharedEndpoint, nil
}

func endpointOption[Option any](endpoint string, withURL func(string) Option) []Option {
	if endpoint == "" {
		return nil
	}

	return []Option{withURL(endpoint)}
}
