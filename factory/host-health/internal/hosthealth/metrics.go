// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"errors"
	"fmt"
	"net/url"
	"time"

	"go.opentelemetry.io/otel/attribute"
	"go.opentelemetry.io/otel/exporters/otlp/otlpmetric/otlpmetrichttp"
	"go.opentelemetry.io/otel/sdk/metric"
	"go.opentelemetry.io/otel/sdk/resource"
)

const metricInterval = 30 * time.Second

var errMetricEndpoint = errors.New("the OpenTelemetry endpoint must be an HTTP or HTTPS URL")

func meterProvider(ctx context.Context, cfg config) (*metric.MeterProvider, error) {
	if cfg.otelEndpoint == "" {
		return metric.NewMeterProvider(), nil
	}

	base, err := url.Parse(cfg.otelEndpoint)
	if err != nil || base.Hostname() == "" || (base.Scheme != "http" && base.Scheme != "https") {
		return nil, errMetricEndpoint
	}

	exporter, err := otlpmetrichttp.New(ctx, otlpmetrichttp.WithEndpointURL(base.JoinPath("v1", "metrics").String()))
	if err != nil {
		return nil, fmt.Errorf("create OpenTelemetry exporter: %w", err)
	}

	return metric.NewMeterProvider(
		metric.WithResource(resource.NewSchemaless(
			attribute.String("service.name", taskQueue),
			attribute.String("service.instance.id", cfg.host),
		)),
		metric.WithReader(metric.NewPeriodicReader(exporter, metric.WithInterval(cfg.otelInterval))),
	), nil
}
