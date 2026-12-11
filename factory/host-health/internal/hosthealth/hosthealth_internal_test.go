// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"io"
	"log/slog"
	"math/big"
	"net"
	"net/http"
	"net/http/httptest"
	"net/http/httputil"
	"net/url"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/stretchr/testify/require"
	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.temporal.io/sdk/testsuite"

	enumspb "go.temporal.io/api/enums/v1"
	sdk "go.temporal.io/sdk/client"
)

const (
	pollTimeout = 30 * time.Second
	pollWait    = 50 * time.Millisecond
	testHost    = "build-1"
	hostFlag    = "--host"
	hostsFlag   = "--hosts"
	addressFlag = "--address"
)

func TestRunPollsBothQueues(t *testing.T) {
	t.Parallel()

	testPollsBothQueues(t, false)
	testPollsBothQueues(t, true)
}

func testPollsBothQueues(t *testing.T, mutualTLS bool) {
	t.Helper()

	var options testsuite.DevServerOptions

	options.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))
	options.ClientOptions = new(sdk.Options)
	options.ClientOptions.Namespace = namespace
	server, err := testsuite.StartDevServer(t.Context(), options)
	require.NoError(t, err, "start dev server")

	t.Cleanup(func() { require.NoError(t, server.Stop(), "stop dev server") })

	args := []string{hostFlag, testHost, addressFlag, server.FrontendHostPort()}
	if mutualTLS {
		args = mutualTLSFlags(t, server.FrontendHostPort())
	}

	args = append(args, "--health-address", freeAddress(t))

	ctx, stop := context.WithCancel(t.Context())
	defer stop()

	done := make(chan error, 1)
	go func() { done <- Run(ctx, args, t.Output(), t.Output()) }()

	polled := func(queue string, kind enumspb.TaskQueueType) bool {
		desc, describeErr := server.Client().DescribeTaskQueue(ctx, queue, kind)

		return describeErr == nil && len(desc.GetPollers()) != 0
	}

	require.Eventually(t, func() bool {
		return polled(taskQueue, enumspb.TASK_QUEUE_TYPE_WORKFLOW)
	}, pollTimeout, pollWait, "no workflow poller on %q with mutual TLS set to %t", taskQueue, mutualTLS)
	require.Eventually(t, func() bool {
		return polled(hostQueue+testHost, enumspb.TASK_QUEUE_TYPE_ACTIVITY)
	}, pollTimeout, pollWait, "no activity poller on %q with mutual TLS set to %t", hostQueue+testHost, mutualTLS)
	require.False(t, polled(hostQueue+testHost, enumspb.TASK_QUEUE_TYPE_WORKFLOW), "workflow poller on the host queue")

	stop()
	require.NoError(t, <-done)
}

// freeAddress returns a loopback address that nothing listens on.
func freeAddress(t *testing.T) string {
	t.Helper()

	var listen net.ListenConfig

	listener, err := listen.Listen(t.Context(), "tcp", "127.0.0.1:0")
	require.NoError(t, err)

	addr := listener.Addr().String()
	require.NoError(t, listener.Close())

	return addr
}

func status(ctx context.Context, url string) int {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return 0
	}

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		return 0
	}

	_ = resp.Body.Close()

	return resp.StatusCode
}

func TestServeTurnsReadyOnceServerOpens(t *testing.T) {
	t.Parallel()

	frontend, health := freeAddress(t), freeAddress(t)

	ctx, stop := context.WithCancel(t.Context())
	defer stop()

	args := []string{hostFlag, testHost, addressFlag, frontend, "--health-address", health}

	done := make(chan error, 1)
	go func() { done <- Run(ctx, args, t.Output(), t.Output()) }()

	require.Eventually(t, func() bool {
		return status(ctx, "http://"+health+"/healthz") == http.StatusOK
	}, pollTimeout, pollWait, "/healthz did not answer with the server closed")
	require.Equal(t, http.StatusServiceUnavailable, status(ctx, "http://"+health+"/readyz"))

	var options testsuite.DevServerOptions

	options.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))
	options.ClientOptions = new(sdk.Options)
	options.ClientOptions.Namespace = namespace
	options.ClientOptions.HostPort = frontend

	server, err := testsuite.StartDevServer(t.Context(), options)
	require.NoError(t, err, "start dev server")

	t.Cleanup(func() { require.NoError(t, server.Stop(), "stop dev server") })

	require.Eventually(t, func() bool {
		return status(ctx, "http://"+health+"/readyz") == http.StatusOK
	}, pollTimeout, pollWait, "/readyz did not turn ready once the server opened")

	stop()
	require.NoError(t, <-done)
	require.Equal(t, 0, status(t.Context(), "http://"+health+"/healthz"), "health server still serving after the drain")
}

func mutualTLSFlags(t *testing.T, frontend string) []string {
	t.Helper()

	upstream, err := url.Parse("http://" + frontend)
	require.NoError(t, err)

	// Terminate mutual TLS here and forward gRPC over HTTP/2 to the dev server.
	proxy := httputil.NewSingleHostReverseProxy(upstream)
	transport := new(http.Transport)
	transport.Protocols = new(http.Protocols)
	transport.Protocols.SetUnencryptedHTTP2(true)
	proxy.Transport = transport

	cert, key := selfSigned(t, 1)
	server := httptest.NewUnstartedServer(proxy)
	server.EnableHTTP2 = true
	server.TLS = new(tls.Config)
	server.TLS.MinVersion = tls.VersionTLS12
	server.TLS.ClientAuth = tls.RequireAndVerifyClientCert
	server.TLS.ClientCAs = x509.NewCertPool()
	require.True(t, server.TLS.ClientCAs.AppendCertsFromPEM(cert))
	server.StartTLS()
	t.Cleanup(server.Close)

	dir := t.TempDir()

	return []string{
		hostFlag, testHost,
		addressFlag, server.Listener.Addr().String(),
		"--tls-ca", write(t, filepath.Join(dir, "ca.pem"), pem.EncodeToMemory(&pem.Block{
			Type: "CERTIFICATE", Bytes: server.Certificate().Raw, Headers: nil,
		})),
		"--tls-cert", write(t, filepath.Join(dir, "leaf.pem"), cert),
		"--tls-key", write(t, filepath.Join(dir, "key.pem"), key),
	}
}

func TestRunRejectsBadFlags(t *testing.T) {
	t.Parallel()

	for diagnostic, cases := range map[string][][]string{
		usage: {
			{},
			{hostFlag, ""},
			{"--nope"},
			{hostFlag, "h", "extra"},
			{hostFlag, "h", "-tls-cert", "c"},
			{hostFlag, "h", "-tls-key", "k"},
			{"--help"},
			{"--version"},
			{"help", certificateCommand, statusCommand},
			{"completion", "bash"},
			{hostFlag, "h", "--json"},
			{hostFlag, "h", certificateCommand, statusCommand},
			{scheduleCommand, applyCommand},
			{scheduleCommand, "--", applyCommand},
			{scheduleCommand, applyCommand, hostsFlag, "h", hostFlag, "h"},
			{hostFlag, "h", "-renew-url", "u"},
			{hostFlag, "h", "-renew-root", "r"},
			{hostFlag, "h", "-renew-url", "u", "-renew-root", "r"},
		},
		certUsage: {
			{certificateCommand, statusCommand},
			{certificateCommand, statusCommand, "-nope=private-argument"},
			{certificateCommand, statusCommand, "--help"},
		},
	} {
		for _, args := range cases {
			var stdout, stderr bytes.Buffer

			var usageErr *UsageError

			require.ErrorAs(t, Run(t.Context(), args, &stdout, &stderr), &usageErr, "Run(%q)", args)
			require.Empty(t, stdout.String(), "Run(%q)", args)
			require.Equal(t, diagnostic+"\n", stderr.String(), "Run(%q)", args)
		}
	}
}

func TestRunReportsFailure(t *testing.T) {
	t.Parallel()

	var stderr bytes.Buffer

	args := []string{hostFlag, testHost, "--tls-ca", filepath.Join(t.TempDir(), "missing.pem")}
	require.Equal(t, 1, errs.ExitCode(Run(t.Context(), args, t.Output(), &stderr)).Int())
	require.Contains(t, stderr.String(), "configure TLS")
}

// stringStream exposes the string-writing path used by shared text output.
type stringStream struct {
	bytes.Buffer
}

func (*stringStream) Write([]byte) (int, error) {
	return 0, io.ErrShortWrite
}

func TestCertificateStatusWritesResultAndDiagnostic(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	cert, _ := selfSigned(t, 1)
	root := write(t, filepath.Join(dir, "root.pem"), cert)
	badRoot := write(t, filepath.Join(dir, "bad.pem"), []byte("invalid PEM"))

	var stdout, stderr stringStream

	args := []string{certificateCommand, statusCommand, "-host", "-host-value", "--state-dir=" + dir, "-root", root}
	require.NoError(t, Run(t.Context(), args, &stdout, &stderr))
	require.Equal(t, "missing\n", stdout.String())
	require.Empty(t, stderr.String())

	stdout.Reset()

	args[len(args)-1] = badRoot
	require.ErrorIs(t, Run(t.Context(), args, &stdout, &stderr), errNoCertificate)
	require.Empty(t, stdout.String())
	require.Equal(t, "host-health: no certificate in file: "+badRoot+"\n", stderr.String())
}

func TestTLSConfig(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	cert, key := selfSigned(t, 1)

	var cfg config

	cfg.tlsCert = write(t, filepath.Join(dir, "leaf.pem"), cert)
	cfg.tlsKey = write(t, filepath.Join(dir, "key.pem"), key)

	conf, err := tlsConfig(cfg)
	require.NoError(t, err)

	renewedCert, renewedKey := selfSigned(t, 2)
	write(t, cfg.tlsCert, renewedCert)
	write(t, cfg.tlsKey, renewedKey)

	leaf, err := conf.GetClientCertificate(new(tls.CertificateRequestInfo))
	require.NoError(t, err)
	require.Equal(t, "2", leaf.Leaf.SerialNumber.String())

	junk := write(t, filepath.Join(dir, "junk.pem"), []byte("SECRET-CONTENT"))
	missing, nonPEM, mismatched := cfg, cfg, cfg
	missing.tlsCA, nonPEM.tlsCA, mismatched.tlsKey = junk+".missing", junk, write(t, junk+".key", key)

	for _, bad := range []config{missing, nonPEM, mismatched} {
		err = serve(t.Context(), slog.New(slog.DiscardHandler), bad)
		require.ErrorContains(t, err, "configure TLS")
		require.NotContains(t, err.Error(), "SECRET")
	}
}

func selfSigned(t *testing.T, serial int64) ([]byte, []byte) {
	t.Helper()

	pub, key, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	var tmpl x509.Certificate

	tmpl.SerialNumber, tmpl.NotAfter = big.NewInt(serial), time.Now().Add(time.Hour)
	der, err := x509.CreateCertificate(rand.Reader, &tmpl, &tmpl, pub, key)
	require.NoError(t, err)

	keyDER, err := x509.MarshalPKCS8PrivateKey(key)
	require.NoError(t, err)

	certBlock := pem.Block{Type: "CERTIFICATE", Bytes: der, Headers: nil}
	keyBlock := pem.Block{Type: "PRIVATE KEY", Bytes: keyDER, Headers: nil}

	return pem.EncodeToMemory(&certBlock), pem.EncodeToMemory(&keyBlock)
}

func write(t *testing.T, path string, data []byte) string {
	t.Helper()

	require.NoError(t, os.WriteFile(path, data, 0o600))

	return path
}
