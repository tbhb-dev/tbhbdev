// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"bufio"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"io"
	"math/big"
	"net"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const (
	hostFlag     = "-host"
	frontendName = "temporal"
)

func TestSharedOptions(t *testing.T) {
	t.Parallel()

	shared := sharedOptions(nil)

	if !shared.LocalActivityWorkerOnly || shared.DisableWorkflowWorker {
		t.Errorf("shared queue options = %+v, want local activities only", shared)
	}

	if shared.WorkerStopTimeout != 25*time.Second {
		t.Errorf("stop timeout = %s, want 25s", shared.WorkerStopTimeout)
	}
}

func TestRunRejectsBadFlags(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{
		nil,
		{hostFlag, ""},
		{hostFlag, "a", "extra"},
		{"-nope"},
		{hostFlag, "a", "-tls-dir", "d"},
		{hostFlag, "a", "-tls-server-name", "n"},
	} {
		err := Run(t.Context(), args, &strings.Builder{})
		if !errors.Is(err, ErrUsage) {
			t.Errorf("Run(%q) = %v, want a usage error", args, err)
		}
	}
}

func TestRunRetriesWithFreshWorkersWhileUnreachable(t *testing.T) {
	t.Parallel()

	ctx, stop := context.WithCancel(t.Context())
	defer stop()

	reader, stderr := io.Pipe()
	logs := bufio.NewScanner(reader)
	done := make(chan error, 1)

	go func() {
		// Nothing listens on port 1.
		done <- Run(ctx, []string{hostFlag, "a", "-address", "127.0.0.1:1", "-retry", "10ms"}, stderr)

		_ = stderr.Close()
	}()

	// Start is memoized, so a second retry log means a second set of workers.
	for range 2 {
		if !logs.Scan() || !strings.Contains(logs.Text(), "retrying") {
			t.Fatalf("no retry log: %q, %v", logs.Text(), logs.Err())
		}
	}

	stop()

	for logs.Scan() {
		continue
	}

	err := <-done
	if err != nil {
		t.Errorf("Run = %v, want nil", err)
	}
}

func check(t *testing.T, err error) {
	t.Helper()

	if err != nil {
		t.Fatal(err)
	}
}

type pair struct{ cert, key []byte }

// selfSigned makes a certificate that is its own CA, so it serves as a trust
// anchor and as the leaf it vouches for.
func selfSigned(t *testing.T, name string) pair {
	t.Helper()

	var tmpl x509.Certificate

	tmpl.SerialNumber, tmpl.Subject.CommonName, tmpl.DNSNames = big.NewInt(1), name, []string{frontendName}
	tmpl.NotBefore, tmpl.NotAfter = time.Now().Add(-time.Hour), time.Now().Add(time.Hour)
	tmpl.KeyUsage = x509.KeyUsageDigitalSignature | x509.KeyUsageCertSign
	tmpl.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageAny}
	tmpl.IsCA, tmpl.BasicConstraintsValid = true, true

	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		t.Fatal(err)
	}

	der, err := x509.CreateCertificate(rand.Reader, &tmpl, &tmpl, key.Public(), key)
	check(t, err)

	keyDER, err := x509.MarshalECPrivateKey(key)
	check(t, err)

	block := func(kind string, data []byte) []byte {
		return pem.EncodeToMemory(&pem.Block{Type: kind, Headers: nil, Bytes: data})
	}

	return pair{block("CERTIFICATE", der), block("EC PRIVATE KEY", keyDER)}
}

// writeDir writes ca as ca.pem and client as the client key pair.
func writeDir(t *testing.T, authority, client pair) string {
	t.Helper()

	dir := t.TempDir()

	for name, data := range map[string][]byte{
		"ca.pem": authority.cert, "client.pem": client.cert, "client-key.pem": client.key,
	} {
		err := os.WriteFile(filepath.Join(dir, name), data, 0o600)
		if err != nil {
			t.Fatal(err)
		}
	}

	return dir
}

// handshake runs a TLS handshake between client and a frontend that serves
// server and requires a client leaf from clients.
func handshake(t *testing.T, server pair, clients []pair, client *tls.Config) error {
	t.Helper()

	var frontend tls.Config

	frontend.MinVersion, frontend.ClientAuth = tls.VersionTLS12, tls.RequireAndVerifyClientCert
	frontend.ClientCAs = x509.NewCertPool()

	keyPair, err := tls.X509KeyPair(server.cert, server.key)
	check(t, err)

	frontend.Certificates = []tls.Certificate{keyPair}

	for _, leaf := range clients {
		frontend.ClientCAs.AppendCertsFromPEM(leaf.cert)
	}

	left, right := net.Pipe()
	done := make(chan error, 1)

	go func() { done <- tls.Server(right, &frontend).HandshakeContext(t.Context()) }()

	clientErr := tls.Client(left, client).HandshakeContext(t.Context())
	// Closing the pipe unblocks a frontend that is still waiting on the client.
	_ = left.Close()

	return errors.Join(clientErr, <-done)
}

func TestClientTLS(t *testing.T) {
	t.Parallel()

	server, rogue := selfSigned(t, frontendName), selfSigned(t, frontendName)
	leaf := selfSigned(t, "host-health")

	for _, scenario := range []struct {
		name, serverName string
		authority        pair
		ok               bool
	}{
		{"good pair", frontendName, server, true},
		{"wrong CA", frontendName, rogue, false},
		{"wrong server name", "other", server, false},
	} {
		t.Run(scenario.name, func(t *testing.T) {
			t.Parallel()

			cfg, err := clientTLS(writeDir(t, scenario.authority, leaf), scenario.serverName)
			if err != nil {
				t.Fatal(err)
			}

			err = handshake(t, server, []pair{leaf}, cfg)
			if (err == nil) != scenario.ok {
				t.Errorf("handshake = %v, want success %t", err, scenario.ok)
			}
		})
	}
}

func TestClientTLSRejectsUnreadableDirectory(t *testing.T) {
	t.Parallel()

	_, err := clientTLS(filepath.Join(t.TempDir(), "missing"), frontendName)
	if err == nil {
		t.Error("clientTLS accepted an unreadable directory")
	}
}

func TestRunFailsOnMissingTLSMaterial(t *testing.T) {
	t.Parallel()

	args := []string{hostFlag, "a", "-tls-dir", t.TempDir(), "-tls-server-name", frontendName}

	err := Run(t.Context(), args, &strings.Builder{})
	if err == nil || errors.Is(err, ErrUsage) {
		t.Errorf("Run = %v, want a failure that is not a usage error", err)
	}
}
