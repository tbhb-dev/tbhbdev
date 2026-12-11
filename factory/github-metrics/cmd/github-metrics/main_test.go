// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"go.opentelemetry.io/otel/sdk/metric/metricdata"

	sdkmetric "go.opentelemetry.io/otel/sdk/metric"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/store"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/recorder"
)

var errFloorRead = errors.New("floor read failed")

type stubLedger struct {
	floor    time.Time
	floorErr error
}

func (stubLedger) Created() time.Time                  { return time.Time{} }
func (s stubLedger) RepairFloor() (time.Time, error)   { return s.floor, s.floorErr }
func (stubLedger) ClaimMilestone(string) (bool, error) { return true, nil }

func (stubLedger) ClaimMilestoneFor(string, uint64) (bool, error) { return true, nil }

func (stubLedger) ReviewPR(string) (store.ReviewPR, bool, error) {
	return store.ReviewPR{ReadyAt: time.Time{}, UpdatedAt: time.Time{}}, false, nil
}

func (stubLedger) PutReviewPR(string, store.ReviewPR) error { return nil }

func TestLogRepairFloor(t *testing.T) {
	t.Parallel()

	var logs bytes.Buffer

	log := slog.New(slog.NewJSONHandler(&logs, nil))
	floor := time.Date(2026, 11, 15, 13, 0, 0, 0, time.UTC)

	err := logRepairFloor(log, stubLedger{floor: floor, floorErr: nil})
	if err != nil {
		t.Fatal(err)
	}

	var entry map[string]string

	err = json.Unmarshal(logs.Bytes(), &entry)
	if err != nil {
		t.Fatal(err)
	}

	if entry["level"] != "INFO" || entry["repair_floor"] != floor.Format(time.RFC3339) ||
		len(entry) != 4 {
		t.Fatalf("log entry = %v, want one info line with only the floor as an attribute", entry)
	}
}

func TestLogRepairFloorReadError(t *testing.T) {
	t.Parallel()

	var logs bytes.Buffer

	log := slog.New(slog.NewJSONHandler(&logs, nil))

	err := logRepairFloor(log, stubLedger{floor: time.Time{}, floorErr: errFloorRead})
	if !errors.Is(err, errFloorRead) || logs.Len() != 0 {
		t.Fatalf(
			"logRepairFloor error = %v, log = %q; want %v and no log",
			err,
			logs.String(),
			errFloorRead,
		)
	}
}

func TestNewRecorderWithoutLedger(t *testing.T) {
	t.Parallel()

	_, err := newRecorder(true, nil, nil, nil, slog.New(slog.DiscardHandler))
	if !errors.Is(err, recorder.ErrNoLedger) {
		t.Fatalf("newRecorder error = %v, want %v", err, recorder.ErrNoLedger)
	}
}

func TestNewRecorderWithoutExport(t *testing.T) {
	t.Parallel()

	consumer, err := newRecorder(false, nil, nil, nil, slog.New(slog.DiscardHandler))
	if err != nil {
		t.Fatal(err)
	}

	if _, ok := consumer.(noopRecorder); !ok {
		t.Fatalf("recorder has type %T, want noopRecorder", consumer)
	}

	err = consumer.Record(t.Context(), "ping", []byte(`{}`))
	if !errors.Is(err, errNoRecorder) {
		t.Fatalf("Record error = %v, want %v", err, errNoRecorder)
	}
}

func TestNewRecorderWithExport(t *testing.T) {
	t.Parallel()

	reader := sdkmetric.NewManualReader()
	provider := sdkmetric.NewMeterProvider(sdkmetric.WithReader(reader))

	t.Cleanup(func() {
		shutdownErr := provider.Shutdown(t.Context())
		if shutdownErr != nil {
			t.Error(shutdownErr)
		}
	})

	var ledger stubLedger

	consumer, err := newRecorder(
		true,
		provider.Meter("test"),
		ledger,
		ledger,
		slog.New(slog.DiscardHandler),
	)
	if err != nil {
		t.Fatal(err)
	}

	if _, ok := consumer.(*recorder.Recorder); !ok {
		t.Fatalf("recorder has type %T, want *recorder.Recorder", consumer)
	}

	err = consumer.Record(t.Context(), "ping", []byte(`{}`))
	if err != nil {
		t.Fatal(err)
	}

	checkEventCounter(t, reader)
}

func checkEventCounter(t *testing.T, reader *sdkmetric.ManualReader) {
	t.Helper()

	var data metricdata.ResourceMetrics

	err := reader.Collect(t.Context(), &data)
	if err != nil {
		t.Fatal(err)
	}

	if len(data.ScopeMetrics) != 1 || len(data.ScopeMetrics[0].Metrics) == 0 {
		t.Fatalf("scope metrics = %v, want counter observations", data.ScopeMetrics)
	}

	measurement := data.ScopeMetrics[0].Metrics[0]
	sum, ok := measurement.Data.(metricdata.Sum[int64])

	if measurement.Name != "github.events" || !ok || len(sum.DataPoints) != 1 ||
		sum.DataPoints[0].Value != 1 {
		t.Fatalf("metric = %v, want one github.events observation", measurement)
	}
}

func TestRunWithoutReconciler(t *testing.T) {
	setupTestService(t)
	t.Setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "")

	address := httptest.NewUnstartedServer(nil)
	addr := address.Listener.Addr().String()
	address.Close()

	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()

	var logs bytes.Buffer

	log := slog.New(slog.NewJSONHandler(&logs, nil))
	done := make(chan error, 1)

	go func() { done <- run(ctx, addr, "*/*", log) }()

	ticker := time.NewTicker(10 * time.Millisecond)
	defer ticker.Stop()

	for probe(addr) != nil {
		select {
		case err := <-done:
			t.Fatalf("service exited before it was healthy: %v", err)
		case <-ctx.Done():
			t.Fatalf("service did not become healthy, shutdown error = %v", <-done)
		case <-ticker.C:
		}
	}

	cancel()

	err := <-done
	if err != nil {
		t.Fatal(err)
	}

	if bytes.Count(logs.Bytes(), []byte(`"level":"INFO","msg":"reconciler disabled"`)) != 1 {
		t.Fatalf("want one INFO line for the disabled reconciler, got %s", logs.String())
	}
}

func setupTestService(t *testing.T) string {
	t.Helper()

	for _, name := range []string{appIDEnv, installationIDEnv, appKeyFileEnv, apiURLEnv} {
		t.Setenv(name, "")
	}

	dir := t.TempDir()
	secretFile := filepath.Join(dir, "secret")
	storeFile := filepath.Join(dir, "store.db")

	t.Setenv("WEBHOOK_SECRET_FILE", secretFile)
	t.Setenv("STORE_FILE", storeFile)

	err := os.WriteFile(secretFile, []byte("test secret"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	return storeFile
}

func TestRunTelemetry(t *testing.T) {
	const metricsPath = "/collector/v1/metrics"

	requests := make(chan string, 2)
	collector := httptest.NewServer(http.HandlerFunc(func(_ http.ResponseWriter, req *http.Request) {
		requests <- req.URL.Path
	}))

	defer collector.Close()

	base := collector.URL + "/collector/"
	for _, test := range []struct {
		name, endpoint, fallback, disabled string
		wantExport                         bool
	}{
		{name: "unset", endpoint: "", fallback: "", disabled: "", wantExport: false},
		{name: "fallback only", endpoint: "", fallback: base, disabled: "", wantExport: false},
		{name: "SDK off", endpoint: base, fallback: "", disabled: " TRUE ", wantExport: false},
		{name: "blocked host", endpoint: "http://192.0.2.1:4318", fallback: "", disabled: "", wantExport: false},
		{name: "allowed explicit endpoint", endpoint: " " + base + " ", fallback: "", disabled: "", wantExport: true},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Setenv("OTEL_EXPORTER_OTLP_ENDPOINT", test.endpoint)
			t.Setenv("TBHB_TELEMETRY_ENDPOINT", test.fallback)
			t.Setenv("OTEL_SDK_DISABLED", test.disabled)
			t.Setenv("TBHB_TELEMETRY_ALLOW_HOSTS", "192.0.2.2")
			t.Setenv("OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", collector.URL+"/override")

			pending := runQueuedJob(t)

			select {
			case path := <-requests:
				if !test.wantExport || path != metricsPath || pending != 0 {
					t.Errorf(
						"export to %q with %d pending jobs, want export = %t to %q",
						path, pending, test.wantExport, metricsPath,
					)
				}
			default:
				if test.wantExport || pending != 1 {
					t.Errorf("no export with %d pending jobs, want export = %t", pending, test.wantExport)
				}
			}
		})
	}
}

// stopAfterRecord ends the service after the queued job reaches its recorder.
type stopAfterRecord struct {
	stop context.CancelFunc
}

func (h stopAfterRecord) Write(record []byte) (int, error) {
	if bytes.Contains(record, []byte(`"msg":"ci job finished"`)) ||
		bytes.Contains(record, []byte(`"msg":"recording failed"`)) {
		h.stop()
	}

	return len(record), nil
}

func runQueuedJob(t *testing.T) int {
	t.Helper()

	file := setupTestService(t)

	repo, err := store.Open(file)
	if err != nil {
		t.Fatal(err)
	}

	_, err = repo.Enqueue("delivery", "workflow_job", []byte(jobBody))

	err = errors.Join(err, repo.Close())
	if err != nil {
		t.Fatal(err)
	}

	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()

	log := slog.New(slog.NewJSONHandler(stopAfterRecord{stop: cancel}, nil))

	err = run(ctx, "127.0.0.1:0", "*/*", log)
	if err != nil {
		t.Fatal(err)
	}

	if !errors.Is(ctx.Err(), context.Canceled) {
		t.Fatal("service did not record the queued job")
	}

	repo, err = store.Open(file)
	if err != nil {
		t.Fatal(err)
	}

	entries, err := repo.Pending(1)

	err = errors.Join(err, repo.Close())
	if err != nil {
		t.Fatal(err)
	}

	return len(entries)
}

func TestReconcilerConfigDisabled(t *testing.T) {
	t.Parallel()

	env := map[string]string{apiURLEnv: defaultGitHubAPI}

	var disabled reconcileConfig

	cfg, err := reconcilerConfig(func(name string) string { return env[name] })
	if err != nil || cfg != disabled {
		t.Fatalf("want disabled configuration, got error %v", err)
	}
}

func TestReconcilerConfigPartial(t *testing.T) {
	t.Parallel()

	for _, test := range []struct{ set, missing string }{
		{appIDEnv, installationIDEnv + ", " + appKeyFileEnv},
		{installationIDEnv, appIDEnv + ", " + appKeyFileEnv},
		{appKeyFileEnv, appIDEnv + ", " + installationIDEnv},
	} {
		env := map[string]string{test.set: "test private value"}
		want := errMissingReconcilerConfig.Error() + ": " + test.missing

		_, err := reconcilerConfig(func(name string) string { return env[name] })
		if !errors.Is(err, errMissingReconcilerConfig) || err.Error() != want {
			t.Errorf("with %s set, want an error naming only %s", test.set, test.missing)
		}
	}
}

func TestReconcilerConfigInvalidIDs(t *testing.T) {
	t.Parallel()

	const invalid = "test private value"

	for name, want := range map[string]error{appIDEnv: errInvalidAppID, installationIDEnv: errInvalidInstallationID} {
		env := map[string]string{
			appIDEnv:          "1",
			installationIDEnv: "2",
			appKeyFileEnv:     "test-key.pem",
		}
		env[name] = invalid

		_, err := reconcilerConfig(func(name string) string { return env[name] })
		if !errors.Is(err, want) || err.Error() != want.Error() {
			t.Errorf("want an error naming %s without its value", name)
		}
	}
}

func TestReconcilerConfigComplete(t *testing.T) {
	t.Parallel()

	const keyFile = "test-key.pem"

	for _, apiURL := range []string{"", defaultGitHubAPI + "/api/v3"} {
		env := map[string]string{
			appIDEnv:          "1",
			installationIDEnv: "2",
			appKeyFileEnv:     keyFile,
			apiURLEnv:         apiURL,
		}

		cfg, err := reconcilerConfig(func(name string) string { return env[name] })
		if err != nil {
			t.Fatal(err)
		}

		wantURL := apiURL
		if wantURL == "" {
			wantURL = defaultGitHubAPI
		}

		want := reconcileConfig{keyFile: keyFile, apiURL: wantURL, appID: 1, installationID: 2}
		if cfg != want {
			t.Fatalf("config = %+v, want %+v", cfg, want)
		}
	}
}

func TestCIBackfillConfig(t *testing.T) {
	t.Parallel()

	for value, days := range map[string]int{"": 0, "o/r:7": 7, "o/r:1": 1} {
		cfg, err := ciBackfillConfig(func(string) string { return value })
		repository := "o/r"

		if days == 0 {
			repository = ""
		}

		if err != nil || cfg.Repository != repository || cfg.Days != days {
			t.Fatalf("config for %q = %+v, error = %v", value, cfg, err)
		}
	}

	for _, value := range []string{
		"o/r:8", "o/r:0", "o/r:-1", "o/r:day", "o/r", "o:7", "o/r/extra:7", "o/..:7", "o/r:7\n",
	} {
		_, err := ciBackfillConfig(func(string) string { return value })
		if err == nil ||
			err.Error() != "GITHUB_CI_BACKFILL must name a repository and days from 1 to 7" {
			t.Fatalf("expected redacted variable error, got %v", err)
		}
	}
}

func TestRunRefusesUnusableRepositoryList(t *testing.T) {
	t.Parallel()

	for _, list := range []string{"", "example", "example/a,", "example/?"} {
		err := run(t.Context(), "127.0.0.1:0", list, slog.New(slog.DiscardHandler))
		if err == nil || !strings.Contains(err.Error(), "TBHBDEV_GITHUB_METRICS_REPOSITORIES") {
			t.Errorf("run with list %q: error = %v, want a refusal naming the setting", list, err)
		}
	}
}

func TestHealthcheckDiagnostics(t *testing.T) {
	t.Parallel()

	unreachable := httptest.NewUnstartedServer(nil)
	closedAddr := unreachable.Listener.Addr().String()
	unreachable.Close()

	unhealthy := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusServiceUnavailable)
	}))
	t.Cleanup(unhealthy.Close)

	healthy := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) {}))
	t.Cleanup(healthy.Close)

	tests := []struct {
		name     string
		addr     string
		wantDiag string
		wantCode int
	}{
		{name: "healthy", addr: healthy.Listener.Addr().String(), wantCode: 0, wantDiag: ""},
		{name: "unreachable", addr: closedAddr, wantCode: 1, wantDiag: "health check"},
		{name: "unhealthy", addr: unhealthy.Listener.Addr().String(), wantCode: 1, wantDiag: "503"},
		{name: "bad address", addr: "not an address", wantCode: 1, wantDiag: "listen address"},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			var stderr bytes.Buffer

			code := runHealthcheck(test.addr, &stderr)
			if code != test.wantCode {
				t.Errorf("runHealthcheck(%q) = %d, want %d", test.addr, code, test.wantCode)
			}

			got := stderr.String()
			if test.wantDiag == "" && got != "" {
				t.Errorf("diagnostic = %q, want none", got)
			}

			if !strings.Contains(got, test.wantDiag) {
				t.Errorf("diagnostic = %q, want it to contain %q", got, test.wantDiag)
			}
		})
	}
}

func TestShutdownSharesOneDeadline(t *testing.T) {
	t.Parallel()

	const timeout = 200 * time.Millisecond

	clock := newShutdownClock(timeout)
	start := time.Now()

	// The server and metric shutdown stalls until the shared deadline.
	serveCtx, cancel := clock.context(context.Background())
	<-serveCtx.Done()
	cancel()

	var out bytes.Buffer

	stalled := func(ctx context.Context) error {
		<-ctx.Done()

		return ctx.Err()
	}

	flushLogs(context.Background(), clock, slog.New(slog.NewTextHandler(&out, nil)), stalled)

	if elapsed := time.Since(start); elapsed >= timeout+timeout/2 {
		t.Fatalf("shutdown took %v, want about one %v window", elapsed, timeout)
	}

	if !strings.Contains(out.String(), "log export did not finish") {
		t.Fatalf("missing warning in %q", out.String())
	}
}

func TestFlushLogsFailureOnlyWarns(t *testing.T) {
	t.Parallel()

	var out bytes.Buffer

	failing := func(context.Context) error { return errFloorRead }

	flushLogs(context.Background(), newShutdownClock(time.Second), slog.New(slog.NewTextHandler(&out, nil)), failing)

	if !strings.Contains(out.String(), "log export did not finish") {
		t.Fatalf("missing warning in %q", out.String())
	}

	if strings.Contains(out.String(), errFloorRead.Error()) {
		t.Fatalf("warning leaks the export error: %q", out.String())
	}
}

func TestFlushLogsAfterDeadlineDoesNotBlock(t *testing.T) {
	t.Parallel()

	clock := newShutdownClock(time.Nanosecond)
	_, cancel := clock.context(context.Background())

	cancel()
	time.Sleep(time.Millisecond)

	done := make(chan struct{})

	go func() {
		flushLogs(context.Background(), clock, slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil)),
			func(ctx context.Context) error {
				<-ctx.Done()

				return ctx.Err()
			})
		close(done)
	}()

	select {
	case <-done:
	case <-time.After(time.Second):
		t.Fatal("flushLogs blocked past the deadline")
	}
}
