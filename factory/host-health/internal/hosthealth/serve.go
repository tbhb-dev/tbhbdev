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

var errNoCertificate = errors.New("no certificate in file")

// tlsConfig builds the client TLS configuration. The key pair loads on every
// handshake, so a renewed leaf takes effect without a restart.
func tlsConfig(cfg config) (*tls.Config, error) {
	conf := new(tls.Config)
	conf.MinVersion = tls.VersionTLS12

	if cfg.tlsCA != "" {
		pem, err := os.ReadFile(cfg.tlsCA)
		if err != nil {
			return nil, fmt.Errorf("read the Temporal CA: %w", err)
		}

		conf.RootCAs = x509.NewCertPool()
		if !conf.RootCAs.AppendCertsFromPEM(pem) {
			return nil, fmt.Errorf("%w: %s", errNoCertificate, cfg.tlsCA)
		}
	}

	if cfg.tlsCert != "" {
		load := func(*tls.CertificateRequestInfo) (*tls.Certificate, error) {
			pair, err := tls.LoadX509KeyPair(cfg.tlsCert, cfg.tlsKey)
			if err != nil {
				return nil, fmt.Errorf("load the client key pair: %w", err)
			}

			return &pair, nil
		}

		// Load once so a bad pair fails at startup instead of at the first dial.
		_, err := load(nil)
		if err != nil {
			return nil, err
		}

		conf.GetClientCertificate = load
	}

	return conf, nil
}

// serve polls both queues until ctx ends.
func serve(ctx context.Context, cfg config) error {
	var options sdk.Options

	options.HostPort, options.Namespace = cfg.address, Namespace

	if cfg.tlsCA != "" || cfg.tlsCert != "" {
		conf, err := tlsConfig(cfg)
		if err != nil {
			return fmt.Errorf("configure TLS: %w", err)
		}

		options.ConnectionOptions.TLS = conf
	}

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
