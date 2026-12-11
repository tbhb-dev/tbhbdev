// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package versioncheck is the version-check leaf: it succeeds when a deployment's current version is the build ID.
package versioncheck

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"os"
	"path/filepath"

	sdk "go.temporal.io/sdk/client"
)

var (
	errNotCurrent = errors.New("build is not the current version")
	errKeyPair    = errors.New("--tls-cert and --tls-key go together")
	errNoCA       = errors.New("no certificate in the CA file")
)

// Options names the deployment and the build ID that must be its current version.
type Options struct {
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

// Run returns nil when options.BuildID is the current version of the deployment.
func Run(ctx context.Context, options Options) error {
	var dial sdk.Options

	dial.HostPort, dial.Namespace = options.Address, options.Namespace

	err := setTLS(&dial, options)
	if err != nil {
		return err
	}

	rpc, err := sdk.DialContext(ctx, dial)
	if err != nil {
		return fmt.Errorf("dial Temporal at %s: %w", options.Address, err)
	}
	defer rpc.Close()

	handle := rpc.WorkerDeploymentClient().GetHandle(options.DeploymentName)

	described, err := handle.Describe(ctx, sdk.WorkerDeploymentDescribeOptions{})
	if err != nil {
		return fmt.Errorf("describe deployment %s: %w", options.DeploymentName, err)
	}

	current := described.Info.RoutingConfig.CurrentVersion
	if current == nil || current.BuildID != options.BuildID {
		return fmt.Errorf("%w: deployment %s wants %s", errNotCurrent, options.DeploymentName, options.BuildID)
	}

	return nil
}
