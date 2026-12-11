// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"log/slog"
	"math/big"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.temporal.io/sdk/testsuite"

	sdk "go.temporal.io/sdk/client"
)

const (
	devQueue     = "ping-test"
	devNamespace = "factory"
)

// startDevServer runs a Temporal dev server from the pinned CLI and returns its address.
func startDevServer(t *testing.T) string {
	t.Helper()

	var options testsuite.DevServerOptions

	options.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))
	options.ClientOptions = new(sdk.Options)
	options.ClientOptions.Namespace = devNamespace
	options.ExtraArgs = []string{"--namespace", devNamespace}

	server, err := testsuite.StartDevServer(t.Context(), options)
	require.NoError(t, err)
	t.Cleanup(func() { require.NoError(t, server.Stop()) })

	return server.FrontendHostPort()
}

// freeAddress returns a loopback address that nothing listens on.
func freeAddress(t *testing.T) string {
	t.Helper()

	var listen net.ListenConfig

	listener, err := listen.Listen(t.Context(), "tcp", "127.0.0.1:0")
	require.NoError(t, err)

	address := listener.Addr().String()
	require.NoError(t, listener.Close())

	return address
}

func clientOptions(address string) sdk.Options {
	var options sdk.Options

	options.HostPort, options.Namespace = address, devNamespace

	return options
}

func TestPingWorkflowEndToEnd(t *testing.T) {
	t.Parallel()

	address := startDevServer(t)
	ctx, stop := context.WithCancel(t.Context())
	done := make(chan error, 1)

	go func() {
		done <- run(ctx, slog.New(slog.DiscardHandler),
			[]string{"-address", address, "-task-queue", devQueue})
	}()

	rpc, err := sdk.DialContext(t.Context(), clientOptions(address))
	require.NoError(t, err)
	t.Cleanup(rpc.Close)

	resultCtx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()

	execution, err := rpc.ExecuteWorkflow(resultCtx, startOptions(), "ping", "hello")
	require.NoError(t, err)

	var got string

	require.NoError(t, execution.Get(resultCtx, &got))

	if got != "hello" {
		t.Fatalf("ping returned %q, want %q", got, "hello")
	}

	// A cancelled context stops the worker and run returns without error.
	stop()
	require.NoError(t, <-done)
}

func TestRunDialFailureNamesAddress(t *testing.T) {
	t.Parallel()

	address := freeAddress(t)

	err := run(t.Context(), slog.New(slog.DiscardHandler), []string{"-address", address})
	if err == nil || !strings.Contains(err.Error(), address) {
		t.Fatalf("run returned %v, want an error naming %s", err, address)
	}
}

func TestRunUsageErrors(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{
		{"-bogus"},
		{"extra"},
		{"-tls-cert", "client.pem"},
		{"-tls-key", "client.key"},
	} {
		err := run(t.Context(), slog.New(slog.DiscardHandler), args)
		if !errors.Is(err, errUsage) {
			t.Fatalf("run(%v) returned %v, want usage error", args, err)
		}
	}
}

func startOptions() sdk.StartWorkflowOptions {
	var options sdk.StartWorkflowOptions

	options.ID, options.TaskQueue = "ping-hello", devQueue

	return options
}

func TestSetTLSUnsetKeepsPlaintext(t *testing.T) {
	t.Parallel()

	var options sdk.Options

	require.NoError(t, setTLS(&options, "", "", "", ""))

	if options.ConnectionOptions.TLS != nil {
		t.Fatalf("setTLS with no flags set %v, want nil", options.ConnectionOptions.TLS)
	}
}

func TestSetTLSBuildsMutualConfig(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	caPath, certPath, keyPath := writeCertificates(t, dir)

	var options sdk.Options

	require.NoError(t, setTLS(&options, caPath, certPath, keyPath, "temporal"))

	config := options.ConnectionOptions.TLS
	if config == nil {
		t.Fatal("setTLS left the TLS config nil")
	}

	if config.ServerName != "temporal" {
		t.Fatalf("ServerName = %q, want temporal", config.ServerName)
	}

	caPEM, err := os.ReadFile(filepath.Clean(caPath))
	require.NoError(t, err)

	want := x509.NewCertPool()
	want.AppendCertsFromPEM(caPEM)

	if config.RootCAs == nil || !config.RootCAs.Equal(want) {
		t.Fatalf("RootCAs = %v, want a pool with the CA", config.RootCAs)
	}

	if len(config.Certificates) != 1 || len(config.Certificates[0].Certificate) != 1 {
		t.Fatalf("Certificates = %v, want the client certificate", config.Certificates)
	}
}

func TestSetTLSRejectsHalfPair(t *testing.T) {
	t.Parallel()

	for _, pair := range [][2]string{{"client.pem", ""}, {"", "client.key"}} {
		var options sdk.Options

		err := setTLS(&options, "", pair[0], pair[1], "")
		if !errors.Is(err, errUsage) {
			t.Fatalf("setTLS(cert %q, key %q) returned %v, want usage error", pair[0], pair[1], err)
		}
	}
}

func TestSetTLSRejectsBadCA(t *testing.T) {
	t.Parallel()

	path := filepath.Join(t.TempDir(), "ca.pem")
	require.NoError(t, os.WriteFile(path, []byte("not a certificate"), 0o600))

	var options sdk.Options

	err := setTLS(&options, path, "", "", "")
	if err == nil || !strings.Contains(err.Error(), path) {
		t.Fatalf("setTLS returned %v, want an error naming %s", err, path)
	}
}

func TestUsageListsTLSFlags(t *testing.T) {
	t.Parallel()

	for _, name := range []string{"-tls-ca", "-tls-cert", "-tls-key", "-tls-server-name"} {
		if !strings.Contains(errUsage.Error(), name) {
			t.Fatalf("usage %q does not list %s", errUsage, name)
		}
	}
}

// writeCertificates makes a CA and a client certificate it signs, and returns their file paths.
func writeCertificates(t *testing.T, dir string) (string, string, string) {
	t.Helper()

	var caTemplate x509.Certificate

	caTemplate.SerialNumber = big.NewInt(1)
	caTemplate.NotBefore, caTemplate.NotAfter = time.Now().Add(-time.Hour), time.Now().Add(time.Hour)
	caTemplate.IsCA, caTemplate.BasicConstraintsValid = true, true
	caTemplate.KeyUsage = x509.KeyUsageCertSign

	caPublic, caKey, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	caDER, err := x509.CreateCertificate(rand.Reader, &caTemplate, &caTemplate, caPublic, caKey)
	require.NoError(t, err)

	var clientTemplate x509.Certificate

	clientTemplate.SerialNumber = big.NewInt(2)
	clientTemplate.NotBefore, clientTemplate.NotAfter = caTemplate.NotBefore, caTemplate.NotAfter
	clientTemplate.KeyUsage = x509.KeyUsageDigitalSignature
	clientTemplate.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}

	clientPublic, clientKey, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	clientDER, err := x509.CreateCertificate(rand.Reader, &clientTemplate, &caTemplate, clientPublic, caKey)
	require.NoError(t, err)

	keyDER, err := x509.MarshalPKCS8PrivateKey(clientKey)
	require.NoError(t, err)

	caPath := writePEM(t, filepath.Join(dir, "ca.pem"), "CERTIFICATE", caDER)
	certPath := writePEM(t, filepath.Join(dir, "client.pem"), "CERTIFICATE", clientDER)
	keyPath := writePEM(t, filepath.Join(dir, "client.key"), "PRIVATE KEY", keyDER)

	return caPath, certPath, keyPath
}

func writePEM(t *testing.T, path, kind string, der []byte) string {
	t.Helper()

	var block pem.Block

	block.Type, block.Bytes = kind, der
	require.NoError(t, os.WriteFile(path, pem.EncodeToMemory(&block), 0o600))

	return path
}
