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
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/tbhb-dev/tbhbdev/factory/host-health/internal/exit"
)

const hostFlag = "-host"

func TestWorkerOptions(t *testing.T) {
	t.Parallel()

	shared, host := sharedOptions(nil), hostOptions(nil)

	if !shared.LocalActivityWorkerOnly || shared.DisableWorkflowWorker {
		t.Errorf("shared queue options = %+v, want local activities only", shared)
	}

	if !host.DisableWorkflowWorker || host.LocalActivityWorkerOnly {
		t.Errorf("host queue options = %+v, want no workflow worker", host)
	}

	// Both drains run together, so one stop timeout under 30 seconds bounds a stop.
	if shared.WorkerStopTimeout != 25*time.Second || host.WorkerStopTimeout != 25*time.Second {
		t.Errorf("stop timeouts = %s and %s, want 25s", shared.WorkerStopTimeout, host.WorkerStopTimeout)
	}

	if got := HostQueue("a1"); got != "host-health-a1" {
		t.Errorf("HostQueue = %q", got)
	}
}

func TestRunRejectsBadFlags(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{nil, {hostFlag, ""}, {hostFlag, "a", "extra"}, {"-nope"}} {
		if got := Run(t.Context(), args, &strings.Builder{}); got != exit.Usage {
			t.Errorf("Run(%q) = %d, want %d", args, got, exit.Usage)
		}
	}
}

func TestHealthHandler(t *testing.T) {
	t.Parallel()

	var ready atomic.Bool

	handler := healthHandler(&ready)

	for _, want := range []int{http.StatusServiceUnavailable, http.StatusOK} {
		for path, wantCode := range map[string]int{"/healthz": http.StatusOK, "/readyz": want} {
			recorder := httptest.NewRecorder()

			handler.ServeHTTP(recorder, httptest.NewRequestWithContext(t.Context(), http.MethodGet, path, nil))

			if recorder.Code != wantCode {
				t.Errorf("ready=%t: GET %s = %d, want %d", ready.Load(), path, recorder.Code, wantCode)
			}
		}

		ready.Store(true)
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
		args := []string{hostFlag, "a", "-address", "127.0.0.1:1", "-retry", "10ms", "-health-address", freeAddr(t)}
		done <- Run(ctx, args, stderr)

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

func TestParseTLSFlags(t *testing.T) {
	t.Parallel()

	cfg, err := parse([]string{hostFlag, "a", "-tls-ca", "ca", "-tls-cert", "c", "-tls-key", "k"}, io.Discard)
	if err != nil || cfg.tls != filesOf("ca", "c", "k") {
		t.Errorf("parse = %+v, %v", cfg, err)
	}

	cfg, err = parse([]string{hostFlag, "a"}, io.Discard)
	if err != nil || cfg.tls != filesOf("", "", "") {
		t.Errorf("parse without TLS flags = %+v, %v", cfg, err)
	}

	for _, args := range [][]string{
		{hostFlag, "a", "-tls-cert", "c"},
		{hostFlag, "a", "-tls-key", "k"},
	} {
		var usage strings.Builder

		_, err = parse(args, &usage)
		if !errors.Is(err, errUsage) || !strings.Contains(usage.String(), "-tls-cert") {
			t.Errorf("parse(%q) = %v, usage %q, want errUsage", args, err, usage.String())
		}
	}
}

func nameOf(common string) pkix.Name {
	var name pkix.Name

	name.CommonName = common

	return name
}

func filesOf(ca, cert, key string) tlsFiles {
	var files tlsFiles

	files.ca, files.cert, files.key = ca, cert, key

	return files
}

func newKey(t *testing.T) ecdsa.PrivateKey {
	t.Helper()

	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil || key == nil {
		t.Errorf("generate key: %v", err)

		var zero ecdsa.PrivateKey

		return zero
	}

	return *key
}

// writePair writes a CA, and a leaf it signs, under dir.
func writePair(t *testing.T, dir string) tlsFiles {
	t.Helper()

	caKey := newKey(t)

	var caTemplate x509.Certificate

	caTemplate.SerialNumber = big.NewInt(1)
	caTemplate.Subject = nameOf("test ca")
	caTemplate.NotBefore = time.Now().Add(-time.Hour)
	caTemplate.NotAfter = time.Now().Add(time.Hour)
	caTemplate.IsCA, caTemplate.BasicConstraintsValid = true, true
	caTemplate.KeyUsage = x509.KeyUsageCertSign

	caDER, err := x509.CreateCertificate(rand.Reader, &caTemplate, &caTemplate, &caKey.PublicKey, &caKey)
	if err != nil {
		t.Fatal(err)
	}

	caCert, err := x509.ParseCertificate(caDER)
	if err != nil {
		t.Fatal(err)
	}

	leafKey := newKey(t)

	var leafTemplate x509.Certificate

	leafTemplate.SerialNumber = big.NewInt(2)
	leafTemplate.Subject = nameOf("host-health")
	leafTemplate.NotBefore, leafTemplate.NotAfter = caTemplate.NotBefore, caTemplate.NotAfter
	leafTemplate.ExtKeyUsage = []x509.ExtKeyUsage{x509.ExtKeyUsageClientAuth}

	leafDER, err := x509.CreateCertificate(rand.Reader, &leafTemplate, caCert, &leafKey.PublicKey, &caKey)
	if err != nil {
		t.Fatal(err)
	}

	keyDER, err := x509.MarshalPKCS8PrivateKey(&leafKey)
	if err != nil {
		t.Fatal(err)
	}

	files := filesOf(
		filepath.Join(dir, "ca.pem"),
		filepath.Join(dir, "leaf.pem"),
		filepath.Join(dir, "leaf-key.pem"),
	)

	writePEM(t, files.ca, "CERTIFICATE", caDER)
	writePEM(t, files.cert, "CERTIFICATE", leafDER)
	writePEM(t, files.key, "PRIVATE KEY", keyDER)

	return files
}

func writePEM(t *testing.T, path, kind string, der []byte) {
	t.Helper()

	var block pem.Block

	block.Type, block.Bytes = kind, der

	err := os.WriteFile(path, pem.EncodeToMemory(&block), 0o600)
	if err != nil {
		t.Fatal(err)
	}
}

func TestTLSConfigPlaintext(t *testing.T) {
	t.Parallel()

	var plaintext tlsFiles

	got, err := tlsConfig(plaintext)
	if got != nil || err != nil {
		t.Errorf("tlsConfig() = %v, %v, want nil, nil", got, err)
	}
}

func TestTLSConfigErrors(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	good := writePair(t, dir)
	junk := filepath.Join(dir, "junk.pem")
	missing := filepath.Join(dir, "missing.pem")

	err := os.WriteFile(junk, []byte("SECRET-CONTENT"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	tests := []struct {
		name  string
		files tlsFiles
		path  string
	}{
		{"missing CA", filesOf(missing, "", ""), missing},
		{"CA without certificate", filesOf(junk, "", ""), junk},
		{"missing pair", filesOf("", missing, missing), missing},
		{"junk pair", filesOf("", junk, junk), junk},
		{"mismatched key", filesOf("", good.cert, junk), junk},
	}

	for _, test := range tests {
		_, err = tlsConfig(test.files)
		if err == nil {
			t.Errorf("%s: no error", test.name)

			continue
		}

		if !strings.Contains(err.Error(), test.path) {
			t.Errorf("%s: error %q does not name %s", test.name, err, test.path)
		}

		if strings.Contains(err.Error(), "SECRET-CONTENT") {
			t.Errorf("%s: error quotes file contents: %v", test.name, err)
		}
	}
}

func TestTLSConfigClientCertificate(t *testing.T) {
	t.Parallel()

	files := writePair(t, t.TempDir())

	config, err := tlsConfig(files)
	if err != nil || config == nil || config.GetClientCertificate == nil {
		t.Errorf("tlsConfig = %v, %v", config, err)

		return
	}

	if config.MinVersion < tls.VersionTLS12 {
		t.Errorf("MinVersion = %#x, want TLS 1.2 or higher", config.MinVersion)
	}

	pemBytes, err := os.ReadFile(files.ca)
	if err != nil {
		t.Fatal(err)
	}

	if want := x509.NewCertPool(); !want.AppendCertsFromPEM(pemBytes) || !config.RootCAs.Equal(want) {
		t.Error("RootCAs does not hold the CA")
	}

	leaf, err := config.GetClientCertificate(new(tls.CertificateRequestInfo))
	if err != nil {
		t.Fatal(err)
	}

	wantPair, err := tls.LoadX509KeyPair(files.cert, files.key)
	if err != nil {
		t.Fatal(err)
	}

	if len(leaf.Certificate) != 1 || string(leaf.Certificate[0]) != string(wantPair.Certificate[0]) {
		t.Error("GetClientCertificate did not return the leaf")
	}
}
