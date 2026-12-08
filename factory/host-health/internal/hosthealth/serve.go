// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"os"

	"go.temporal.io/sdk/worker"

	sdk "go.temporal.io/sdk/client"
)

// sharedOptions makes the worker of the shared queue run local activities
// only, so the shared queue never carries a task for another host.
func sharedOptions() worker.Options {
	var options worker.Options

	options.LocalActivityWorkerOnly = true

	return options
}

// hostOptions makes the worker of the host queue poll activities only.
func hostOptions() worker.Options {
	var options worker.Options

	options.DisableWorkflowWorker = true

	return options
}

// tlsConfig builds the client TLS configuration of the Temporal connection.
// It returns nil for plaintext when no file is set. The key pair loads on every
// connection, so a renewed leaf takes effect without a restart.
func tlsConfig(files tlsFiles) (*tls.Config, error) {
	var plaintext tlsFiles

	if files == plaintext {
		// The SDK uses a nil configuration for plaintext.
		var none *tls.Config

		return none, nil
	}

	config := new(tls.Config)
	config.MinVersion = tls.VersionTLS12

	if files.ca != "" {
		pem, err := os.ReadFile(files.ca)
		if err != nil {
			return nil, fmt.Errorf("read the Temporal CA: %w", err)
		}

		config.RootCAs = x509.NewCertPool()
		if !config.RootCAs.AppendCertsFromPEM(pem) {
			return nil, fmt.Errorf("%w in %s", errNoCertificate, files.ca)
		}
	}

	if files.cert != "" {
		// Load once so a bad pair fails at startup instead of at the first dial.
		_, err := loadKeyPair(files)
		if err != nil {
			return nil, err
		}

		config.GetClientCertificate = func(*tls.CertificateRequestInfo) (*tls.Certificate, error) {
			return loadKeyPair(files)
		}
	}

	return config, nil
}

var (
	errNoCertificate  = errors.New("no certificate")
	errInvalidKeyPair = errors.New("invalid key pair")

	_ error = (*os.PathError)(nil)
)

// loadKeyPair reads the client leaf. Its errors name the files, never contents.
func loadKeyPair(files tlsFiles) (*tls.Certificate, error) {
	pair, err := tls.LoadX509KeyPair(files.cert, files.key)
	if err != nil {
		if pathError, ok := errors.AsType[*os.PathError](err); ok {
			return nil, fmt.Errorf("read the client key pair: %w", pathError)
		}

		return nil, fmt.Errorf("%w for the client key pair in %s and %s", errInvalidKeyPair, files.cert, files.key)
	}

	return &pair, nil
}

// serve polls both queues until ctx ends.
func serve(ctx context.Context, cfg config) error {
	var options sdk.Options

	options.HostPort, options.Namespace = cfg.address, Namespace

	tlsOptions, err := tlsConfig(cfg.tls)
	if err != nil {
		return fmt.Errorf("configure TLS: %w", err)
	}

	options.ConnectionOptions.TLS = tlsOptions

	rpc, err := sdk.DialContext(ctx, options)
	if err != nil {
		return fmt.Errorf("connect to Temporal: %w", err)
	}
	defer rpc.Close()

	shared := worker.New(rpc, SharedQueue, sharedOptions())
	host := worker.New(rpc, HostQueue(cfg.host), hostOptions())

	err = shared.Start()
	if err != nil {
		return fmt.Errorf("start the shared queue worker: %w", err)
	}
	defer shared.Stop()

	err = host.Start()
	if err != nil {
		return fmt.Errorf("start the host queue worker: %w", err)
	}
	defer host.Stop()

	<-ctx.Done()

	return nil
}
