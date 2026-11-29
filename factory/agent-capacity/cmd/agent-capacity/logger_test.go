// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"testing"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"

	sdklog "go.opentelemetry.io/otel/sdk/log"
)

type recordingLogs struct {
	records []sdklog.Record
}

func (r *recordingLogs) Export(_ context.Context, records []sdklog.Record) error {
	for i := range records {
		r.records = append(r.records, records[i].Clone())
	}

	return nil
}

func (*recordingLogs) Shutdown(context.Context) error   { return nil }
func (*recordingLogs) ForceFlush(context.Context) error { return nil }

func TestCollectorLogsReachOTelProvider(t *testing.T) {
	t.Parallel()

	var (
		stderr   bytes.Buffer
		exported recordingLogs
	)

	provider := sdklog.NewLoggerProvider(sdklog.WithProcessor(sdklog.NewSimpleProcessor(&exported)))
	logger := collectorLogger(&stderr, provider)

	logger.ErrorContext(t.Context(), "source read failed", "class", "read")

	require.Len(t, exported.records, 1)
	assert.Equal(t, "source read failed", exported.records[0].Body().AsString())
	assert.Equal(t, 1, exported.records[0].AttributesLen())
	assertLogs(t, &stderr, "source read failed")
}
