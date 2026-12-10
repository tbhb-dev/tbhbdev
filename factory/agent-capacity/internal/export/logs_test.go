// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package export_test

import (
	"context"
	"io"
	"log/slog"
	"math"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/stretchr/testify/assert"
	"github.com/stretchr/testify/require"
	"go.opentelemetry.io/contrib/bridges/otelslog"
	"go.opentelemetry.io/otel/sdk/resource"
	"google.golang.org/protobuf/proto"

	logexport "go.opentelemetry.io/proto/otlp/collector/logs/v1"

	"github.com/tbhb-dev/tbhbdev/factory/agent-capacity/internal/export"
)

func TestLogProviderPostsRecords(t *testing.T) {
	received := make(chan *logexport.ExportLogsServiceRequest, 1)
	paths := make(chan string, 1)
	server := httptest.NewServer(http.HandlerFunc(func(response http.ResponseWriter, request *http.Request) {
		body, err := io.ReadAll(request.Body)
		assert.NoError(t, err)

		message := &logexport.ExportLogsServiceRequest{ResourceLogs: nil}
		assert.NoError(t, proto.Unmarshal(body, message))
		assert.Equal(t, "secret", request.Header.Get("Authorization"))

		paths <- request.URL.Path

		received <- message

		response.WriteHeader(http.StatusOK)
	}))
	t.Cleanup(server.Close)

	t.Setenv("OTEL_EXPORTER_OTLP_PROTOCOL", "")
	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", "")
	t.Setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")
	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", "")
	t.Setenv("OTEL_EXPORTER_OTLP_HEADERS", "Authorization=secret")
	t.Setenv("OTEL_SERVICE_NAME", "")

	provider, err := export.NewLogProvider(t.Context(), server.URL)
	require.NoError(t, err)

	slog.New(otelslog.NewHandler("test", otelslog.WithLoggerProvider(provider))).
		InfoContext(t.Context(), "collector started", "class", "read")
	require.NoError(t, provider.Shutdown(t.Context()))

	assert.Equal(t, "/v1/logs", <-paths)

	request := <-received
	require.Len(t, request.GetResourceLogs(), 1)

	serviceNames := map[string]string{}
	for _, attr := range request.GetResourceLogs()[0].GetResource().GetAttributes() {
		serviceNames[attr.GetKey()] = attr.GetValue().GetStringValue()
	}

	assert.Equal(t, "agent-capacity", serviceNames["service.name"])

	logs := request.GetResourceLogs()[0].GetScopeLogs()[0].GetLogRecords()
	require.Len(t, logs, 1)
	assert.Equal(t, "collector started", logs[0].GetBody().GetStringValue())
	assert.Equal(t, "class", logs[0].GetAttributes()[0].GetKey())
	assert.Equal(t, "test", request.GetResourceLogs()[0].GetScopeLogs()[0].GetScope().GetName())
	assert.WithinDuration(t, time.Now(), time.Unix(0, logTime(logs[0].GetTimeUnixNano())), time.Minute)
}

func TestLogProviderEnvironment(t *testing.T) {
	t.Setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")
	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_ENDPOINT", "")

	for _, testCase := range []struct {
		wantErr       error
		general, logs string
	}{
		{nil, "", ""},
		{nil, "", httpProtocol},
		{nil, grpcProtocol, ""},
		{nil, unknownProtocol, grpcProtocol},
		{export.ErrProtocol, unknownProtocol, ""},
	} {
		t.Setenv("OTEL_EXPORTER_OTLP_PROTOCOL", testCase.general)
		t.Setenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", testCase.logs)
		t.Setenv("OTEL_RESOURCE_ATTRIBUTES", "")

		provider, err := export.NewLogProvider(t.Context(), "http://127.0.0.1:4317")
		require.ErrorIs(t, err, testCase.wantErr)

		if testCase.wantErr != nil {
			assert.Nil(t, provider)

			continue
		}

		require.NotNil(t, provider)
		require.NoError(t, provider.Shutdown(context.Background()))
	}

	t.Setenv("OTEL_EXPORTER_OTLP_LOGS_PROTOCOL", httpProtocol)
	provider, err := export.NewLogProvider(t.Context(), "http://[")
	require.ErrorContains(t, err, "join shared endpoint path")
	assert.Nil(t, provider)

	t.Setenv("OTEL_RESOURCE_ATTRIBUTES", "malformed")
	provider, err = export.NewLogProvider(t.Context(), "")
	require.ErrorIs(t, err, resource.ErrPartialResource)
	assert.Nil(t, provider)
}

func logTime(nanos uint64) int64 {
	return int64(min(nanos, math.MaxInt64))
}
