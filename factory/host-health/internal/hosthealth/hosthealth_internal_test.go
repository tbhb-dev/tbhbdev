// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package hosthealth

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/pem"
	"math/big"
	"os"
	"path/filepath"
	"testing"

	"github.com/stretchr/testify/require"
)

func TestRunRejectsBadFlags(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{{"extra"}, {"-nope"}, {"-tls-cert", "c"}, {"-tls-key", "k"}} {
		require.Equal(t, exitUsage, Run(t.Context(), args, t.Output()), "Run(%q)", args)
	}
}

func TestTLSConfig(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	cert, key := selfSigned(t, 1)
	cfg, ok := parse([]string{
		"-tls-ca", write(t, filepath.Join(dir, "ca.pem"), cert),
		"-tls-cert", write(t, filepath.Join(dir, "leaf.pem"), cert),
		"-tls-key", write(t, filepath.Join(dir, "key.pem"), key),
	}, t.Output())
	require.True(t, ok)

	conf, err := tlsConfig(cfg)
	require.NoError(t, err)
	require.NotNil(t, conf.RootCAs)
	require.NotNil(t, conf.GetClientCertificate)
	require.EqualValues(t, tls.VersionTLS12, conf.MinVersion)

	assertLeaf(t, conf, "1")
	renewedCert, renewedKey := selfSigned(t, 2)
	write(t, cfg.tlsCert, renewedCert)
	write(t, cfg.tlsKey, renewedKey)
	assertLeaf(t, conf, "2")

	junk := write(t, filepath.Join(dir, "junk.pem"), []byte("SECRET-CONTENT"))
	missing, nonPEM, mismatched := cfg, cfg, cfg
	missing.tlsCA, nonPEM.tlsCA, mismatched.tlsKey = junk+".missing", junk, write(t, junk+".key", key)

	for _, bad := range []config{missing, nonPEM, mismatched} {
		err = serve(t.Context(), bad)
		require.ErrorContains(t, err, "configure TLS")
		require.NotContains(t, err.Error(), "SECRET")
	}
}

func assertLeaf(t *testing.T, conf *tls.Config, serial string) {
	t.Helper()

	got, err := conf.GetClientCertificate(new(tls.CertificateRequestInfo))
	require.NoError(t, err)
	require.Equal(t, serial, got.Leaf.SerialNumber.String())
}

func selfSigned(t *testing.T, serial int64) ([]byte, []byte) {
	t.Helper()

	pub, key, err := ed25519.GenerateKey(rand.Reader)
	require.NoError(t, err)

	var tmpl x509.Certificate

	tmpl.SerialNumber, tmpl.IsCA, tmpl.BasicConstraintsValid = big.NewInt(serial), true, true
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
