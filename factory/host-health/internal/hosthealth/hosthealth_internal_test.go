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
	"crypto/x509/pkix"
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

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/exit"
)

const (
	hostFlag     = "-host"
	frontendName = "temporal"
)

func TestWorkerOptions(t *testing.T) {
	t.Parallel()

	shared, host := sharedOptions(nil), hostOptions(nil)

	if !shared.LocalActivityWorkerOnly || shared.DisableWorkflowWorker {
		t.Errorf("shared queue options = %+v, want local activities only", shared)
	}

	if !host.DisableWorkflowWorker || host.LocalActivityWorkerOnly {
		t.Errorf("host queue options = %+v, want no workflow worker", host)
	}

	if shared.WorkerStopTimeout != 25*time.Second || host.WorkerStopTimeout != 25*time.Second {
		t.Errorf("stop timeouts = %s, %s, want 25s", shared.WorkerStopTimeout, host.WorkerStopTimeout)
	}

	if got := HostQueue("a1"); got != "host-health-a1" {
		t.Errorf("HostQueue = %q", got)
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
		if got := Run(t.Context(), args, &strings.Builder{}); got != exit.Usage {
			t.Errorf("Run(%q) = %d, want %d", args, got, exit.Usage)
		}
	}
}

func TestRunRetriesWithFreshWorkersWhileUnreachable(t *testing.T) {
	t.Parallel()

	ctx, stop := context.WithCancel(t.Context())
	defer stop()

	reader, stderr := io.Pipe()
	logs := bufio.NewScanner(reader)
	done := make(chan int, 1)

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

	if got := <-done; got != exit.OK {
		t.Errorf("Run = %d, want %d", got, exit.OK)
	}
}

// must panics when err is set, which fails the test run from any goroutine.
func must[T any](value T, err error) T { //nolint:ireturn // A generic result is the point.
	if err != nil {
		panic(err)
	}

	return value
}

func encode(kind string, der []byte) []byte {
	var block pem.Block

	block.Type, block.Bytes = kind, der

	return pem.EncodeToMemory(&block)
}

// issue signs a certificate for name with authority, or self-signs a CA when
// authority is nil. It returns the certificate and key, then both as PEM.
func issue(
	t *testing.T, authority *x509.Certificate, caKey *ecdsa.PrivateKey, name string, usage x509.ExtKeyUsage,
) (*x509.Certificate, *ecdsa.PrivateKey, []byte, []byte) {
	t.Helper()

	var (
		tmpl    x509.Certificate
		subject pkix.Name
	)

	subject.CommonName = name
	tmpl.SerialNumber, tmpl.Subject, tmpl.DNSNames = big.NewInt(1), subject, []string{frontendName}
	tmpl.NotBefore, tmpl.NotAfter = time.Now().Add(-time.Hour), time.Now().Add(time.Hour)
	tmpl.KeyUsage, tmpl.ExtKeyUsage = x509.KeyUsageDigitalSignature|x509.KeyUsageCertSign, []x509.ExtKeyUsage{usage}
	tmpl.IsCA, tmpl.BasicConstraintsValid = authority == nil, true

	key := must(ecdsa.GenerateKey(elliptic.P256(), rand.Reader))
	parent, parentKey := &tmpl, key

	if authority != nil {
		parent, parentKey = authority, caKey
	}

	der := must(x509.CreateCertificate(rand.Reader, &tmpl, parent, &key.PublicKey, parentKey))
	keyDER := must(x509.MarshalECPrivateKey(key))

	return must(x509.ParseCertificate(der)), key, encode("CERTIFICATE", der), encode("EC PRIVATE KEY", keyDER)
}

// materialDir writes a CA, a frontend leaf and two client leaves: the
// host-health leaf as client.pem and its replacement as client-next.pem.
func materialDir(t *testing.T) string {
	t.Helper()

	dir := t.TempDir()
	authority, caKey, caPEM, _ := issue(t, nil, nil, "test-ca", x509.ExtKeyUsageAny)
	files := map[string][]byte{"ca.pem": caPEM}

	for _, leaf := range []struct {
		file, name string
		usage      x509.ExtKeyUsage
	}{
		{"server", frontendName, x509.ExtKeyUsageServerAuth},
		{"client", "host-health", x509.ExtKeyUsageClientAuth},
		{"client-next", "host-health-next", x509.ExtKeyUsageClientAuth},
	} {
		_, _, certPEM, keyPEM := issue(t, authority, caKey, leaf.name, leaf.usage)
		files[leaf.file+".pem"], files[leaf.file+"-key.pem"] = certPEM, keyPEM
	}

	for name, data := range files {
		err := os.WriteFile(filepath.Join(dir, name), data, 0o600)
		if err != nil {
			t.Fatal(err)
		}
	}

	return dir
}

// handshake runs a TLS handshake against a frontend that requires client
// certificates and returns the common name of the client leaf it saw.
func handshake(t *testing.T, dir string, client *tls.Config) (string, error) {
	t.Helper()

	pair, err := tls.LoadX509KeyPair(filepath.Join(dir, "server.pem"), filepath.Join(dir, "server-key.pem"))
	if err != nil || client == nil {
		return "", net.ErrClosed
	}

	var frontend tls.Config

	frontend.MinVersion, frontend.Certificates = tls.VersionTLS12, []tls.Certificate{pair}
	frontend.ClientAuth, frontend.ClientCAs = tls.RequireAndVerifyClientCert, client.RootCAs

	left, right := net.Pipe()
	server, done := tls.Server(right, &frontend), make(chan error, 1)

	go func() { done <- server.HandshakeContext(t.Context()) }()

	err = tls.Client(left, client).HandshakeContext(t.Context())
	if err != nil {
		_ = left.Close()
	}

	serverErr := <-done
	_ = left.Close()
	_ = right.Close()

	certs := server.ConnectionState().PeerCertificates
	if err != nil || serverErr != nil || len(certs) == 0 {
		return "", errors.Join(err, serverErr)
	}

	return certs[0].Subject.CommonName, nil
}

func TestClientTLS(t *testing.T) {
	t.Parallel()

	dir := materialDir(t)

	cfg, err := clientTLS(dir, frontendName)
	if err != nil {
		t.Fatal(err)
	}

	name, err := handshake(t, dir, cfg)
	if err != nil || name != "host-health" {
		t.Errorf("handshake = %q, %v, want the host-health leaf", name, err)
	}

	wrong, err := clientTLS(dir, "other")
	if err != nil {
		t.Fatal(err)
	}

	name, err = handshake(t, dir, wrong)
	if err == nil {
		t.Errorf("wrong server name accepted for %q", name)
	}

	// The next handshake on the same config sees the replacement leaf.
	for _, file := range []string{".pem", "-key.pem"} {
		err = os.Rename(filepath.Join(dir, "client-next"+file), filepath.Join(dir, "client"+file))
		if err != nil {
			t.Fatal(err)
		}
	}

	name, err = handshake(t, dir, cfg)
	if err != nil || name != "host-health-next" {
		t.Errorf("rotated handshake = %q, %v, want the replacement leaf", name, err)
	}
}

func TestClientTLSRejectsInvalidMaterial(t *testing.T) {
	t.Parallel()

	// server-key.pem holds no certificate and matches no leaf.
	for _, file := range []string{"ca.pem", "client.pem", "client-key.pem"} {
		dir := materialDir(t)

		err := os.Rename(filepath.Join(dir, "server-key.pem"), filepath.Join(dir, file))
		if err != nil {
			t.Fatal(err)
		}

		_, err = clientTLS(dir, frontendName)
		if err == nil {
			t.Errorf("clientTLS accepted invalid %q", file)
		}
	}
}

func TestRunFailsOnMissingTLSMaterial(t *testing.T) {
	t.Parallel()

	args := []string{hostFlag, "a", "-tls-dir", t.TempDir(), "-tls-server-name", frontendName}
	if got := Run(t.Context(), args, &strings.Builder{}); got != exit.Failure {
		t.Errorf("Run = %d, want %d", got, exit.Failure)
	}
}
