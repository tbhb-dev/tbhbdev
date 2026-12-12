// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package testkit

import (
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"fmt"
	"math/big"
	"net"
	"net/url"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/rogpeppe/go-internal/testscript"
)

const (
	certBackdate = 2 * time.Hour
	pemCert      = "CERTIFICATE"
	pemKey       = "PRIVATE KEY"
)

var errGoldenMismatch = errors.New("golden mismatch")

// CompareGolden compares actual with the fixture at path byte for byte.
func CompareGolden(path string, actual []byte) error {
	want, err := os.ReadFile(path) // #nosec G304 -- The caller supplies its test fixture path.
	if err != nil {
		return fmt.Errorf("read golden fixture: %w", err)
	}

	if !bytes.Equal(actual, want) {
		return fmt.Errorf("%s: %w\nwant %q\ngot  %q", path, errGoldenMismatch, want, actual)
	}

	return nil
}

// FreeAddress returns a loopback address that nothing listens on.
func FreeAddress(t *testing.T) string {
	t.Helper()

	var listen net.ListenConfig

	listener, err := listen.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("find a free address: %v", err)

		return ""
	}

	defer func() {
		closeErr := listener.Close()
		if closeErr != nil {
			t.Errorf("close the free address: %v", closeErr)
		}
	}()

	return listener.Addr().String()
}

// HoldAddress listens on a loopback address until the script ends and returns
// it, so that the address is in use for the script.
func HoldAddress(env *testscript.Env) (string, error) {
	var listen net.ListenConfig

	listener, err := listen.Listen(context.Background(), "tcp", "127.0.0.1:0")
	if err != nil {
		return "", fmt.Errorf("hold an address: %w", err)
	}

	env.Defer(func() {
		closeErr := listener.Close()
		if closeErr != nil {
			env.T().Log("release the held address:", closeErr)
		}
	})

	return listener.Addr().String(), nil
}

// LinkedBinary returns the path of a binary that the test links as data. The
// environment variable holds its runfiles path.
func LinkedBinary(envVar string) string {
	return filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv(envVar))
}

// Cert is a certificate with its key.
type Cert struct {
	Cert *x509.Certificate
	Key  *ecdsa.PrivateKey
}

// IssueCert makes a certificate with the given URI that ends after life,
// signed by parent, or a self-signed authority when parent is nil.
func IssueCert(parent *Cert, uri *url.URL, life time.Duration) (Cert, error) {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return Cert{}, fmt.Errorf("make a key: %w", err)
	}

	var tmpl x509.Certificate

	tmpl.SerialNumber = big.NewInt(1)
	tmpl.NotBefore, tmpl.NotAfter = time.Now().Add(-certBackdate), time.Now().Add(life)
	tmpl.IsCA, tmpl.BasicConstraintsValid, tmpl.KeyUsage = parent == nil, true, x509.KeyUsageCertSign
	tmpl.URIs = []*url.URL{uri}
	signer, signerKey := &tmpl, key

	if parent != nil {
		signer, signerKey = parent.Cert, parent.Key
	}

	der, err := x509.CreateCertificate(rand.Reader, &tmpl, signer, &key.PublicKey, signerKey)
	if err != nil {
		return Cert{}, fmt.Errorf("sign a certificate: %w", err)
	}

	cert, err := x509.ParseCertificate(der)
	if err != nil {
		return Cert{}, fmt.Errorf("parse a certificate: %w", err)
	}

	return Cert{Cert: cert, Key: key}, nil
}

// CertPEM returns the certificate in PEM form.
func (c Cert) CertPEM() []byte {
	return pem.EncodeToMemory(&pem.Block{Type: pemCert, Bytes: c.Cert.Raw, Headers: nil})
}

// KeyPEM returns the key in PKCS #8 PEM form.
func (c Cert) KeyPEM() ([]byte, error) {
	der, err := x509.MarshalPKCS8PrivateKey(c.Key)
	if err != nil {
		return nil, fmt.Errorf("encode a key: %w", err)
	}

	return pem.EncodeToMemory(&pem.Block{Type: pemKey, Bytes: der, Headers: nil}), nil
}
