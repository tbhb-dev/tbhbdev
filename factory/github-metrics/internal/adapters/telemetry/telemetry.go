// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package telemetry sets up metric export.
package telemetry

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"syscall"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetrichttp"
	"go.opentelemetry.io/otel/metric"
	"go.opentelemetry.io/otel/metric/noop"
	"go.opentelemetry.io/otel/sdk/metric/metricdata"
	"go.opentelemetry.io/otel/sdk/resource"

	sdkmetric "go.opentelemetry.io/otel/sdk/metric"
)

var _ error = syscall.Errno(0)

const idleConnTimeout = 45 * time.Second

var errDefaultTransport = errors.New("default HTTP transport is not an *http.Transport")

// Watcher follows the export cycle, so that the source of the counters can
// keep its input until an export has carried it out.
type Watcher interface {
	// Collect runs at the start of each collection, before the counters are
	// read, and returns the number of inputs not yet exported.
	Collect() int64
	// Exported runs after the export of the last collection succeeded.
	Exported()
}

// Settings holds the collector URL and the export decision made by the caller.
type Settings struct {
	Endpoint string
	Enabled  bool
}

// Setup exports cumulative metrics every 60 seconds. When export is disabled,
// it returns a no-op meter. Shutdown exports the final observations before
// closing. The watcher sees each collection and each successful export.
//
//nolint:ireturn // Setup returns the standard meter interface.
func Setup(
	ctx context.Context,
	serviceName, version string,
	settings Settings,
	watcher Watcher,
) (func(context.Context) error, metric.Meter, error) {
	if !settings.Enabled {
		return func(context.Context) error { return nil }, noop.NewMeterProvider().Meter(serviceName), nil
	}

	endpoint, err := url.JoinPath(settings.Endpoint, "v1", "metrics")
	if err != nil {
		return nil, nil, fmt.Errorf("build metric endpoint: %w", err)
	}

	client, err := newHTTPClient()
	if err != nil {
		return nil, nil, err
	}

	exporter, err := otlpmetrichttp.New(ctx,
		otlpmetrichttp.WithEndpointURL(endpoint),
		otlpmetrichttp.WithHTTPClient(client),
		otlpmetrichttp.WithTemporalitySelector(sdkmetric.CumulativeTemporalitySelector),
	)
	if err != nil {
		return nil, nil, fmt.Errorf("create metric exporter: %w", err)
	}

	provider := sdkmetric.NewMeterProvider(
		sdkmetric.WithReader(
			sdkmetric.NewPeriodicReader(
				retryExporter{Exporter: exporter, watcher: watcher},
				sdkmetric.WithInterval(time.Minute),
			),
		),
		sdkmetric.WithResource(resource.NewSchemaless(
			attribute.String("service.name", serviceName),
			attribute.String("service.version", version),
		)),
	)

	meter := provider.Meter(serviceName)

	_, err = meter.Int64ObservableGauge(
		"github_metrics.queue.unexported",
		metric.WithDescription("Queued webhook entries recorded but not yet exported."),
		metric.WithInt64Callback(func(_ context.Context, observer metric.Int64Observer) error {
			observer.Observe(watcher.Collect())

			return nil
		}),
	)
	if err != nil {
		return nil, nil, errors.Join(
			fmt.Errorf("create unexported gauge: %w", err),
			provider.Shutdown(ctx),
		)
	}

	return provider.Shutdown, meter, nil
}

func newHTTPClient() (*http.Client, error) {
	defaultTransport, ok := http.DefaultTransport.(*http.Transport)
	if !ok {
		return nil, errDefaultTransport
	}

	transport := defaultTransport.Clone()
	transport.IdleConnTimeout = idleConnTimeout

	//nolint:exhaustruct_v5 // Use Go's client defaults with the tuned transport.
	return &http.Client{Transport: transport}, nil
}

type retryExporter struct {
	*otlpmetrichttp.Exporter

	watcher Watcher
}

func (exporter retryExporter) Export(
	ctx context.Context,
	metrics *metricdata.ResourceMetrics,
) error {
	err := exporter.Exporter.Export(ctx, metrics)
	if err == nil {
		exporter.watcher.Exported()

		return nil
	}

	retryable := errors.Is(err, syscall.ECONNRESET) || errors.Is(err, io.EOF) ||
		errors.Is(err, io.ErrUnexpectedEOF)
	if !retryable || ctx.Err() != nil {
		return fmt.Errorf("export metrics: %w", err)
	}

	retryErr := exporter.Exporter.Export(ctx, metrics)
	if retryErr != nil {
		return fmt.Errorf("retry metric export: %w", retryErr)
	}

	exporter.watcher.Exported()

	return nil
}
