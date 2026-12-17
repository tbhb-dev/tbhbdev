// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package serve is the serve leaf: it runs a Temporal worker beside an HTTP server until a signal drains both.
package serve

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"sync/atomic"
	"time"

	"go.temporal.io/sdk/worker"
	"go.temporal.io/sdk/workflow"

	sdk "go.temporal.io/sdk/client"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/mode"
	"go.tbhb.dev/tbhbdev/factory/workflows/internal/policy/engine"
)

const (
	readHeaderTimeout = 5 * time.Second
	readTimeout       = 10 * time.Second
	writeTimeout      = 10 * time.Second
	idleTimeout       = time.Minute
	drainTimeout      = 20 * time.Second
	maxBodyBytes      = 1 << 10
	taskQueue         = "factory"
	dialAttempts      = 10
	dialDelay         = 2 * time.Second
	dialInfoWindow    = 5 * time.Second
)

var (
	errKeyPair = errors.New("--tls-cert and --tls-key go together")
	errNoCA    = errors.New("no certificate in the CA file")
)

// Options configures the HTTP server and the Temporal worker.
type Options struct {
	Listen  string
	Version string

	Address        string
	Namespace      string
	DeploymentName string
	BuildID        string

	// The TLS settings stay empty for a plaintext frontend.
	TLSCA         string
	TLSCert       string
	TLSKey        string
	TLSServerName string
}

// Register loads the admission policies before registering workflows and activities.
func Register(registerWorkflow, registerActivity func(any), files fs.FS) error {
	policies, err := engine.Load(files)
	if err != nil {
		return fmt.Errorf("initialize admission: %w", err)
	}

	registerWorkflow(Issue)
	registerWorkflow(PR)
	registerWorkflow(Plan)
	registerActivity(policies.Decide)

	return nil
}

// Issue records the routing input for an issue opening.
func Issue(ctx workflow.Context) (json.RawMessage, error) {
	return recordRoutingInput(ctx, "issue_opened")
}

// PR records the routing input for a pull request opening.
func PR(ctx workflow.Context) (json.RawMessage, error) {
	return recordRoutingInput(ctx, "pr_opened")
}

// Plan records the routing input for a plan opening.
func Plan(ctx workflow.Context) (json.RawMessage, error) {
	return recordRoutingInput(ctx, "plan_opened")
}

// recordRoutingInput returns the dispatcher's routing projection as sent on the opening signal.
func recordRoutingInput(ctx workflow.Context, signalName string) (json.RawMessage, error) {
	var input json.RawMessage

	workflow.GetSignalChannel(ctx, signalName).Receive(ctx, &input)

	return input, nil
}

// retry calls dial until it succeeds, the attempts run out, or ctx ends. It returns the last dial error.
func retry(ctx context.Context, dial func(context.Context) error, delay time.Duration) error {
	var err error

	for attempt := range dialAttempts {
		err = dial(ctx)
		if err == nil {
			return nil
		}

		if attempt == dialAttempts-1 {
			break
		}

		select {
		case <-ctx.Done():
			return fmt.Errorf("dial Temporal: %w", errors.Join(err, ctx.Err()))
		case <-time.After(delay):
		}
	}

	return fmt.Errorf("dial Temporal: %w", err)
}

// setTLS gives the dial options TLS settings from the options. It leaves them plaintext when none is set.
func setTLS(dial *sdk.Options, options Options) error {
	if options.TLSCA == "" && options.TLSCert == "" && options.TLSKey == "" && options.TLSServerName == "" {
		return nil
	}

	if (options.TLSCert == "") != (options.TLSKey == "") {
		return errKeyPair
	}

	config := new(tls.Config)
	config.MinVersion = tls.VersionTLS12
	config.ServerName = options.TLSServerName

	if options.TLSCA != "" {
		pem, err := os.ReadFile(filepath.Clean(options.TLSCA))
		if err != nil {
			return fmt.Errorf("read Temporal CA: %w", err)
		}

		config.RootCAs = x509.NewCertPool()
		if !config.RootCAs.AppendCertsFromPEM(pem) {
			return fmt.Errorf("%w: %s", errNoCA, options.TLSCA)
		}
	}

	if options.TLSCert != "" {
		pair, err := tls.LoadX509KeyPair(options.TLSCert, options.TLSKey)
		if err != nil {
			return fmt.Errorf("load Temporal client key pair: %w", err)
		}

		config.Certificates = []tls.Certificate{pair}
	}

	dial.ConnectionOptions.TLS = config

	return nil
}

// Handler answers GET /healthz with 200 while ready reports true and 503 otherwise, and GET /version with 200 and
// the build version.
func Handler(version string, ready func() bool) http.Handler {
	mux := http.NewServeMux()

	mux.HandleFunc("GET /healthz", func(writer http.ResponseWriter, _ *http.Request) {
		if !ready() {
			writer.WriteHeader(http.StatusServiceUnavailable)

			return
		}

		writer.WriteHeader(http.StatusOK)
	})
	mux.HandleFunc("GET /version", func(writer http.ResponseWriter, _ *http.Request) {
		writer.Header().Set("Content-Type", "text/plain; charset=utf-8")
		writer.WriteHeader(http.StatusOK)

		_, err := io.WriteString(writer, version+"\n")
		if err != nil {
			return
		}
	})

	return http.MaxBytesHandler(mux, maxBodyBytes)
}

// Run serves HTTP and polls the factory task queue until ctx is canceled, then drains the worker and the server.
func Run(ctx context.Context, options Options) error {
	var lc net.ListenConfig

	listener, err := lc.Listen(ctx, "tcp", options.Listen)
	if err != nil {
		return fmt.Errorf("listen on %q: %w", options.Listen, err)
	}

	var running atomic.Bool

	srv := new(http.Server)
	srv.Handler = Handler(options.Version, running.Load)
	srv.ReadHeaderTimeout = readHeaderTimeout
	srv.ReadTimeout = readTimeout
	srv.WriteTimeout = writeTimeout
	srv.IdleTimeout = idleTimeout

	served := make(chan error, 1)

	go func() { served <- srv.Serve(listener) }()

	var workErr error

	if mode.Skeleton(options.DeploymentName, options.BuildID) {
		// With no worker to wait for, the HTTP server alone is the service, so it is ready once it serves.
		running.Store(true)

		workErr = await(ctx, options, served)
	} else {
		workErr = poll(ctx, options, &running, served)
	}

	drainCtx, cancel := context.WithTimeout(context.WithoutCancel(ctx), drainTimeout)
	defer cancel()

	err = srv.Shutdown(drainCtx)
	if err != nil && !errors.Is(err, http.ErrServerClosed) {
		err = fmt.Errorf("drain: %w", err)
	} else {
		err = nil
	}

	return errors.Join(workErr, err)
}

// poll runs the worker until ctx ends or the HTTP server fails, and marks running while the worker polls.
func poll(ctx context.Context, options Options, running *atomic.Bool, served <-chan error) error {
	var dial sdk.Options

	dial.HostPort, dial.Namespace = options.Address, options.Namespace
	dial.ConnectionOptions.GetSystemInfoTimeout = dialInfoWindow

	err := setTLS(&dial, options)
	if err != nil {
		return err
	}

	var rpc sdk.Client

	err = retry(ctx, func(ctx context.Context) error {
		var dialErr error

		rpc, dialErr = sdk.DialContext(ctx, dial)
		if dialErr != nil {
			return fmt.Errorf("connect: %w", dialErr)
		}

		return nil
	}, dialDelay)
	if err != nil {
		if ctx.Err() != nil {
			return nil
		}

		return fmt.Errorf("%s: %w", options.Address, err)
	}
	defer rpc.Close()

	var workerOptions worker.Options

	workerOptions.WorkerStopTimeout = drainTimeout
	workerOptions.DeploymentOptions = worker.DeploymentOptions{
		UseVersioning: true,
		Version: worker.WorkerDeploymentVersion{
			DeploymentName: options.DeploymentName,
			BuildID:        options.BuildID,
		},
		DefaultVersioningBehavior: workflow.VersioningBehaviorAutoUpgrade,
	}

	poller := worker.New(rpc, taskQueue, workerOptions)

	err = Register(poller.RegisterWorkflow, poller.RegisterActivity, engine.Embedded)
	if err != nil {
		return err
	}

	err = poller.Start()
	if err != nil {
		return fmt.Errorf("start worker on %s: %w", taskQueue, err)
	}

	running.Store(true)

	defer poller.Stop()
	defer running.Store(false)

	select {
	case err = <-served:
		return fmt.Errorf("serve on %q: %w", options.Listen, err)
	case <-ctx.Done():
		return nil
	}
}

// await serves HTTP without a worker until ctx ends or the HTTP server fails. A break-glass deploy runs this way
// while Temporal is down.
func await(ctx context.Context, options Options, served <-chan error) error {
	select {
	case err := <-served:
		return fmt.Errorf("serve on %q: %w", options.Listen, err)
	case <-ctx.Done():
		return nil
	}
}
