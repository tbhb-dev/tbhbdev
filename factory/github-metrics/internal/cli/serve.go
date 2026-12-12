// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli

import (
	"bytes"
	"cmp"
	"context"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"
	"sync"
	"sync/atomic"
	"time"

	"go.opentelemetry.io/otel/metric"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/ghclient"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/receiver"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/store"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/adapters/telemetry"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/reconcile"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/recorder"
	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/worker"
)

const (
	shutdownTimeout = 10 * time.Second
	pollInterval    = time.Second
)

var (
	errNoSecretFile = errors.New(webhookFileEnv + " is not set")
	errEmptySecret  = errors.New("webhook secret file is empty")
	errNoStoreFile  = errors.New(storeFileEnv + " is not set")
	errNoRecorder   = errors.New("no recorder is configured")
)

// serveService serves until ctx ends or a component fails, logging JSON records to stdout. A failure is
// logged as an exit record and returned.
func serveService(ctx context.Context, settings Settings, version string, stdout io.Writer) error {
	log := slog.New(slog.NewJSONHandler(stdout, nil))

	err := run(ctx, settings, version, log)
	if err != nil {
		log.ErrorContext(ctx, "exit", "error", err)
	}

	return err
}

func run(ctx context.Context, settings Settings, version string, log *slog.Logger) error {
	secret, err := webhookSecret(settings.WebhookSecretFile)
	if err != nil {
		return err
	}

	repo, err := openStore(settings)
	if err != nil {
		return err
	}

	stdout := log

	log, shutdownLogs, err := telemetry.NewLogger(ctx, "github-metrics", version, settings.Metrics, stdout.Handler())
	if err != nil {
		return errors.Join(err, repo.Close())
	}

	clock := newShutdownClock(shutdownTimeout)

	defer flushLogs(ctx, clock, stdout, shutdownLogs)

	err = logRepairFloor(log, repo)
	if err != nil {
		return errors.Join(err, repo.Close())
	}

	srv := receiver.NewServer(settings.Listen, receiver.Handler(secret, repo, settings.Scope, log))

	return errors.Join(serve(ctx, clock, srv, repo, log, settings, version), repo.Close())
}

func serve(
	ctx context.Context,
	clock *shutdownClock,
	srv *http.Server,
	repo *store.Bolt,
	log *slog.Logger,
	settings Settings,
	version string,
) error {
	metrics, scope := settings.Metrics, settings.Scope

	ctx, stop := context.WithCancel(ctx)
	defer stop()

	relay := new(exportRelay)

	shutdownTelemetry, meter, err := telemetry.Setup(ctx, "github-metrics", version, metrics, relay)
	if err != nil {
		return fmt.Errorf("set up telemetry: %w", err)
	}

	consumer, loop, client, err := newConsumers(ctx, settings, meter, repo, log)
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

	backfillDone := startBackfill(ctx, client, repo, log, settings.Backfill)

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

func webhookSecret(file string) ([]byte, error) {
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

func openStore(settings Settings) (*store.Bolt, error) {
	if settings.StoreFile == "" {
		return nil, errNoStoreFile
	}

	repo, err := store.Open(settings.StoreFile, store.WithFloorReset(settings.FloorReset))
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
	issueEpoch time.Time,
) (worker.Recorder, error) {
	if !exporting {
		return noopRecorder{}, nil
	}

	consumer, err := recorder.New(meter, ledger, records, log, issueEpoch)
	if err != nil {
		return nil, fmt.Errorf("create recorder: %w", err)
	}

	if !issueEpoch.IsZero() {
		_, err = meter.Int64ObservableGauge("github.issue.import_epoch",
			metric.WithInt64Callback(func(_ context.Context, observer metric.Int64Observer) error {
				observer.Observe(issueEpoch.Unix())

				return nil
			}))
		if err != nil {
			return nil, fmt.Errorf("create github.issue.import_epoch gauge: %w", err)
		}
	}

	return consumer, nil
}

type noopRecorder struct{}

func (noopRecorder) Record(_ context.Context, _ string, _ []byte) error { return errNoRecorder }
