// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"io"
	"math/big"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const hostFlag = "-host"

func TestWorkerOptions(t *testing.T) {
	t.Parallel()

	shared, host := sharedOptions(), hostOptions()

	if !shared.LocalActivityWorkerOnly || shared.DisableWorkflowWorker {
		t.Errorf("shared queue options = %+v, want local activities only", shared)
	}

	if !host.DisableWorkflowWorker || host.LocalActivityWorkerOnly {
		t.Errorf("host queue options = %+v, want no workflow worker", host)
	}

	if got := HostQueue("a1"); got != "host-health-a1" {
		t.Errorf("HostQueue = %q", got)
	}
}

func TestRunRejectsBadFlags(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{nil, {hostFlag, ""}, {hostFlag, "a", "extra"}, {"-nope"}} {
		if got := Run(t.Context(), args, &strings.Builder{}); got != exitUsage {
			t.Errorf("Run(%q) = %d, want %d", args, got, exitUsage)
		}
	}
}

func TestParseTLSFlags(t *testing.T) {
	t.Parallel()

	cfg, err := parse([]string{hostFlag, "a", "-tls-ca", "ca", "-tls-cert", "c", "-tls-key", "k"}, io.Discard)
	if err != nil || cfg.tlsCA != "ca" || cfg.tlsCert != "c" || cfg.tlsKey != "k" {
		t.Errorf("parse = %+v, %v", cfg, err)
	}

	for _, args := range [][]string{{hostFlag, "a", "-tls-cert", "c"}, {hostFlag, "a", "-tls-key", "k"}} {
		if got := Run(t.Context(), args, io.Discard); got != exitUsage {
			t.Errorf("Run(%q) = %d, want %d", args, got, exitUsage)
		}
	}
}

// selfSigned returns a throwaway self-signed certificate and its key as PEM.
func selfSigned(t *testing.T, serial int64) ([]byte, []byte) {
	t.Helper()

	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil || key == nil {
		t.Errorf("generate key: %v", err)

		return nil, nil
	}

	var tmpl x509.Certificate

	tmpl.SerialNumber, tmpl.IsCA, tmpl.BasicConstraintsValid = big.NewInt(serial), true, true
	tmpl.NotBefore, tmpl.NotAfter = time.Now().Add(-time.Hour), time.Now().Add(time.Hour)

	der, err := x509.CreateCertificate(rand.Reader, &tmpl, &tmpl, &key.PublicKey, key)
	keyDER, keyErr := x509.MarshalPKCS8PrivateKey(key)

	if err != nil || keyErr != nil {
		t.Errorf("create certificate: %v, %v", err, keyErr)
	}

	var certBlock, keyBlock pem.Block

	certBlock.Type, certBlock.Bytes = "CERTIFICATE", der
	keyBlock.Type, keyBlock.Bytes = "PRIVATE KEY", keyDER

	return pem.EncodeToMemory(&certBlock), pem.EncodeToMemory(&keyBlock)
}

func write(t *testing.T, path string, data []byte) string {
	t.Helper()

	err := os.WriteFile(path, data, 0o600)
	if err != nil {
		t.Errorf("write %s: %v", path, err)
	}

	return path
}

func TestTLSConfig(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	cert1, key1 := selfSigned(t, 1)
	cert2, key2 := selfSigned(t, 2)

	var cfg config

	cfg.tlsCA = write(t, filepath.Join(dir, "ca.pem"), cert1)
	cfg.tlsCert = write(t, filepath.Join(dir, "leaf.pem"), cert1)
	cfg.tlsKey = write(t, filepath.Join(dir, "leaf-key.pem"), key1)

	conf, err := tlsConfig(cfg)
	if err != nil || conf == nil || conf.RootCAs == nil || conf.MinVersion != tls.VersionTLS12 {
		t.Errorf("tlsConfig = %v, %v", conf, err)

		return
	}

	for _, want := range []string{"1", "2"} {
		got, getErr := conf.GetClientCertificate(new(tls.CertificateRequestInfo))
		if getErr != nil || got == nil || got.Leaf == nil || got.Leaf.SerialNumber.String() != want {
			t.Errorf("GetClientCertificate serial = %v, want %s", getErr, want)

			return
		}

		// Renew the leaf in place, as the certificate agent does.
		write(t, cfg.tlsCert, cert2)
		write(t, cfg.tlsKey, key2)
	}

	junk := write(t, filepath.Join(dir, "junk.pem"), []byte("SECRET-CONTENT"))
	missing, nonPEM, mismatched := cfg, cfg, cfg
	missing.tlsCA, nonPEM.tlsCA, mismatched.tlsKey = junk+".missing", junk, write(t, junk+".key", key1)

	for _, bad := range []config{missing, nonPEM, mismatched} {
		_, err = tlsConfig(bad)
		if err == nil || strings.Contains(err.Error(), "SECRET") {
			t.Errorf("tlsConfig(%+v) = %v, want an error without file contents", bad, err)
		}
	}
}
