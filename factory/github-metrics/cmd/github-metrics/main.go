// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command github-metrics runs the webhook receiver, queue worker and optional reconciler.
//
// WEBHOOK_SECRET_FILE names a file that contains the App's webhook secret.
//
// STORE_FILE names the store file for the webhook queue and dedupe table.
//
// OTEL_EXPORTER_OTLP_ENDPOINT opts in to metric and log export. Each log
// record goes to standard output as JSON and to the collector as an OTLP log. OTEL_SDK_DISABLED can
// disable export, and TBHB_TELEMETRY_ALLOW_HOSTS allows non-loopback collectors.
// Reconciliation requires enabled metric export.
// GITHUB_APP_ID and GITHUB_INSTALLATION_ID are positive integers that identify
// the GitHub App and its installation. GITHUB_APP_KEY_FILE names the App's
// private key file. Set all three to configure reconciliation.
// GITHUB_API_URL is the GitHub API base and defaults to https://api.github.com.
//
// TBHBDEV_GITHUB_METRICS_REPOSITORIES and the --repositories flag, which
// overrides it, list the repositories the service acts on, in the shared
// repofilter syntax. The webhook receiver, the reconcile walk and the CI
// backfill ignore every other repository. An unset, empty or invalid list
// stops the service from starting.
//
// LISTEN_ADDR is the listen address and defaults to :8080. The health check
// probes that address, or loopback when its host is a wildcard.
//
// With -healthcheck the command probes the local health endpoint and exits
// 0 or 1, so a container health check works in an image that has no shell.
package main

import (
	"bytes"
	"cmp"
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"time"

	"go.opentelemetry.io/otel/metric"
	"go.tbhb.dev/tbhbdev/factory/support/output"
	"go.tbhb.dev/tbhbdev/factory/support/repofilter"

	sharedtelemetry "go.tbhb.dev/tbhbdev/factory/support/telemetry"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/ghclient"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/receiver"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/store"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/telemetry"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/reconcile"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/recorder"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/worker"
)

const (
	repositoriesEnv = "TBHBDEV_GITHUB_METRICS_REPOSITORIES"
	version         = "0.0.0-dev"
	shutdownTimeout = 10 * time.Second
	probeTimeout    = 3 * time.Second
	pollInterval    = time.Second
)

var (
	errNoSecretFile = errors.New("WEBHOOK_SECRET_FILE is not set")
	errEmptySecret  = errors.New("webhook secret file is empty")
	errNoStoreFile  = errors.New("STORE_FILE is not set")
	errNoRecorder   = errors.New("no recorder is configured")
	errUnhealthy    = errors.New("unexpected status")
)

func main() {
	healthcheck := flag.Bool("healthcheck", false, "probe the health endpoint and exit")
	repositories := flag.String("repositories", os.Getenv(repositoriesEnv),
		"comma-separated owner/name patterns with * globs and ! exclusions (env: "+repositoriesEnv+")")

	flag.Parse()

	addr := os.Getenv("LISTEN_ADDR")
	if addr == "" {
		addr = ":8080"
	}

	if *healthcheck {
		os.Exit(runHealthcheck(addr, os.Stderr))
	}

	log := slog.New(slog.NewJSONHandler(os.Stdout, nil))

	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	err := run(ctx, addr, *repositories, log)

	stop()

	if err != nil {
		log.Error("exit", "error", err)
		os.Exit(1)
	}
}

func run(ctx context.Context, addr, repositories string, log *slog.Logger) error {
	scope, scopeErr := repofilter.Parse(repositories)
	if scopeErr != nil {
		return fmt.Errorf("configure --repositories or %s: %w", repositoriesEnv, scopeErr)
	}

	var metrics telemetry.Settings

	if strings.TrimSpace(os.Getenv("OTEL_EXPORTER_OTLP_ENDPOINT")) != "" {
		var options sharedtelemetry.Options

		resolved, err := sharedtelemetry.Resolve(options)
		if err != nil {
			return fmt.Errorf("resolve telemetry: %w", err)
		}

		metrics = telemetry.Settings{Endpoint: resolved.Endpoint, Enabled: !resolved.Disabled && resolved.Allowed}
	}

	cfg, err := reconcilerConfig(os.Getenv)
	if err != nil {
		return err
	}

	backfillCfg, err := ciBackfillConfig(os.Getenv)
	if err != nil {
		return err
	}

	backfillCfg.Scope = scope

	secret, err := webhookSecret()
	if err != nil {
		return err
	}

	repo, err := openStore()
	if err != nil {
		return err
	}

	stdout := log

	log, shutdownLogs, err := telemetry.NewLogger(ctx, "github-metrics", version, metrics, stdout.Handler())
	if err != nil {
		return errors.Join(err, repo.Close())
	}

	clock := newShutdownClock(shutdownTimeout)

	defer flushLogs(ctx, clock, stdout, shutdownLogs)

	err = logRepairFloor(log, repo)
	if err != nil {
		return errors.Join(err, repo.Close())
	}

	srv := receiver.NewServer(addr, receiver.Handler(secret, repo, scope, log))

	return errors.Join(serve(ctx, clock, srv, repo, log, cfg, scope, backfillCfg, metrics), repo.Close())
}

func serve(
	ctx context.Context,
	clock *shutdownClock,
	srv *http.Server,
	repo *store.Bolt,
	log *slog.Logger,
	cfg reconcileConfig,
	scope repofilter.Filter,
	backfillCfg reconcile.CIConfig,
	metrics telemetry.Settings,
) error {
	ctx, stop := context.WithCancel(ctx)
	defer stop()

	relay := new(exportRelay)

	shutdownTelemetry, meter, err := telemetry.Setup(ctx, "github-metrics", version, metrics, relay)
	if err != nil {
		return fmt.Errorf("set up telemetry: %w", err)
	}

	consumer, loop, client, err := newConsumers(ctx, metrics.Enabled, cfg, scope, meter, repo, log)
	if err != nil {
		shutdownCtx, cancel := clock.context(ctx)
		defer cancel()

		return errors.Join(err, shutdownTelemetry(shutdownCtx))
	}

	queueWorker := newWorker(repo, scopedRecorder{next: consumer, scope: scope}, log, relay, metrics.Enabled)

	workerErr := startWorker(ctx, stop, queueWorker)
	reconcileErr := startReconciler(ctx, loop, stop)

	serveErr := make(chan error, 1)

	go func() { serveErr <- srv.ListenAndServe() }()

	log.InfoContext(ctx, "listening")

	backfillDone := startBackfill(ctx, client, repo, log, backfillCfg)

	select {
	case err = <-serveErr:
		// Shut down the worker and reconciler before closing their store.
	case <-ctx.Done():
	}

	stop()

	shutdownCtx, cancel := clock.context(ctx)
	defer cancel()

	<-backfillDone

	return errors.Join(
		err,
		srv.Shutdown(shutdownCtx),
		<-workerErr,
		<-reconcileErr,
		shutdownTelemetry(shutdownCtx),
	)
}

// shutdownClock gives every shutdown step one shared deadline, fixed when the
// first step asks for it, so the steps together stay within the timeout.
type shutdownClock struct {
	deadline time.Time
	once     sync.Once
	timeout  time.Duration
}

func newShutdownClock(timeout time.Duration) *shutdownClock {
	return &shutdownClock{deadline: time.Time{}, once: sync.Once{}, timeout: timeout}
}

// context returns a context, detached from ctx's cancellation, that ends at the
// shared deadline. A step that starts after the deadline gets a context that is
// already done, so it returns at once.
func (c *shutdownClock) context(ctx context.Context) (context.Context, context.CancelFunc) {
	c.once.Do(func() { c.deadline = time.Now().Add(c.timeout) })

	return context.WithDeadline(context.WithoutCancel(ctx), c.deadline)
}

// flushLogs exports the records still batched, within the shared shutdown deadline. A
// failed export never changes the exit status: standard output has the records
// and reports the failure without its text, which can name the collector.
func flushLogs(ctx context.Context, clock *shutdownClock, stdout *slog.Logger, shutdown func(context.Context) error) {
	ctx, cancel := clock.context(ctx)
	defer cancel()

	if shutdown(ctx) != nil {
		stdout.WarnContext(ctx, "log export did not finish")
	}
}

// exportRelay hands the export cycle to the worker, which the telemetry set-up
// must precede.
type exportRelay struct {
	worker atomic.Pointer[worker.Worker]
}

func (r *exportRelay) Collect() int64 {
	queueWorker := r.worker.Load()
	if queueWorker == nil {
		return 0
	}

	return queueWorker.Collect()
}

func (r *exportRelay) Exported() {
	queueWorker := r.worker.Load()
	if queueWorker != nil {
		queueWorker.Exported()
	}
}

// newWorker builds the queue worker; when telemetry is exported it holds queued
// entries until the relay reports an export.
func newWorker(
	repo *store.Bolt,
	consumer worker.Recorder,
	log *slog.Logger,
	relay *exportRelay,
	exporting bool,
) *worker.Worker {
	queueWorker := worker.New(repo, consumer, log)
	if exporting {
		queueWorker.HoldUntilExported()
		relay.worker.Store(queueWorker)
	}

	return queueWorker
}

func startWorker(ctx context.Context, stop context.CancelFunc, w *worker.Worker) <-chan error {
	done := make(chan error, 1)

	go func() {
		done <- w.Run(ctx, pollInterval)

		stop()
	}()

	return done
}

func startBackfill(
	ctx context.Context,
	client *ghclient.Reader,
	repo reconcile.Ledger,
	log *slog.Logger,
	cfg reconcile.CIConfig,
) <-chan struct{} {
	done := make(chan struct{})
	if client == nil || cfg.Days <= 0 {
		close(done)

		return done
	}

	go func() {
		defer close(done)

		reconcile.BackfillCI(ctx, client, repo, log, cfg, time.Now())
	}()

	return done
}

func webhookSecret() ([]byte, error) {
	file := os.Getenv("WEBHOOK_SECRET_FILE")
	if file == "" {
		return nil, errNoSecretFile
	}

	raw, err := readConfiguredFile(file)
	if err != nil {
		return nil, fmt.Errorf("read webhook secret: %w", err)
	}

	secret := bytes.TrimRight(raw, "\r\n")
	if len(secret) == 0 {
		return nil, errEmptySecret
	}

	return secret, nil
}

// readConfiguredFile confines each credential read to its configured directory.
func readConfiguredFile(path string) ([]byte, error) {
	dir, name := filepath.Split(path)

	root, err := os.OpenRoot(cmp.Or(dir, "."))
	if err != nil {
		return nil, fmt.Errorf("open configured directory: %w", err)
	}

	data, err := root.ReadFile(name)

	return data, errors.Join(err, root.Close())
}

func openStore() (*store.Bolt, error) {
	file := os.Getenv("STORE_FILE")
	if file == "" {
		return nil, errNoStoreFile
	}

	resetFloor := os.Getenv("RECONCILE_FLOOR_RESET") == "1"

	repo, err := store.Open(file, store.WithFloorReset(resetFloor))
	if err != nil {
		return nil, fmt.Errorf("open store: %w", err)
	}

	return repo, nil
}

func logRepairFloor(log *slog.Logger, ledger recorder.Ledger) error {
	floor, err := ledger.RepairFloor()
	if err != nil {
		return fmt.Errorf("read repair floor: %w", err)
	}

	log.Info("repair floor", slog.Time("repair_floor", floor))

	return nil
}

//nolint:ireturn // The worker accepts either recorder through its interface.
func newRecorder(
	exporting bool,
	meter metric.Meter,
	ledger recorder.Ledger,
	records recorder.PushRecords,
	log *slog.Logger,
) (worker.Recorder, error) {
	if !exporting {
		return noopRecorder{}, nil
	}

	consumer, err := recorder.New(meter, ledger, records, log)
	if err != nil {
		return nil, fmt.Errorf("create recorder: %w", err)
	}

	return consumer, nil
}

type noopRecorder struct{}

func (noopRecorder) Record(_ context.Context, _ string, _ []byte) error { return errNoRecorder }

// runHealthcheck probes the local health endpoint, writes a diagnostic on failure
// and returns the exit code.
func runHealthcheck(addr string, stderr io.Writer) int {
	err := probe(addr)
	if err == nil {
		return 0
	}

	streams := output.Streams{Stdout: io.Discard, Stderr: stderr, StdinTTY: false, StdoutTTY: false, StderrTTY: false}

	writer, resolveErr := output.Resolve(nil, output.Plain, nil, streams)
	if resolveErr != nil {
		return 1
	}

	diagErr := writer.Diagnostic(err)
	if diagErr != nil {
		return 1
	}

	return 1
}

// probe asks the local health endpoint.
func probe(addr string) error {
	url, err := receiver.HealthURL(addr)
	if err != nil {
		return fmt.Errorf("health check: %w", err)
	}

	ctx, cancel := context.WithTimeout(context.Background(), probeTimeout)
	defer cancel()

	req, err := http.NewRequestWithContext( //nolint:gosec // The probe uses the operator-configured listener.
		ctx,
		http.MethodGet,
		url,
		nil,
	)
	if err != nil {
		return fmt.Errorf("health check request: %w", err)
	}

	resp, err := http.DefaultClient.Do(req) //nolint:gosec // own address
	if err != nil {
		return fmt.Errorf("health check: %w", err)
	}

	_ = resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("health check: %w: %d", errUnhealthy, resp.StatusCode)
	}

	return nil
}
