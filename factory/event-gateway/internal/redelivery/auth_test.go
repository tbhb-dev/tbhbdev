// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// cspell:ignore testpackage

package redelivery //nolint:testpackage // Exercise redaction and signer failures through private state.

import (
	"bytes"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/rsa"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const secretKey = "test-key-material"

func TestRedaction(t *testing.T) {
	t.Parallel()

	file := keyFile(t, keyPEM("RSA PRIVATE KEY", x509.MarshalPKCS1PrivateKey(testKey(t))))
	client, err := NewClient(Options{nil, nil, "", file, "", 0})
	noError(t, err)

	for _, value := range []any{client, *client, client.cache.token} {
		if fmt.Sprintf("%v %+v %#v", value, value, value) != strings.Repeat(redacted+" ", 2)+redacted ||
			slog.AnyValue(value).Resolve().String() != redacted {
			t.Fatal("formatter or logger exposed credentials")
		}
	}
}

func TestOptions(t *testing.T) {
	t.Parallel()

	file := keyFile(t, keyPEM("PRIVATE KEY", pkcs8(t, testKey(t))))
	start := time.Unix(0, 0).UTC()

	defaults, err := NewClient(Options{nil, nil, "", file, "", 42})
	noError(t, err)

	if defaults.options.BaseURL != "https://api.github.com" || defaults.path != "/app/installations/42/access_tokens" ||
		defaults.options.Now == nil || defaults.options.HTTPClient == http.DefaultClient {
		t.Error("expected default options and the installation token path")
	}

	custom, err := NewClient(
		Options{new(http.Client), func() time.Time { return start }, "", file, "https://example.test//", 0},
	)
	noError(t, err)

	redirect := custom.options.HTTPClient.CheckRedirect(nil, nil)
	if custom.options.BaseURL != "https://example.test" || !custom.options.Now().Equal(start) ||
		!errors.Is(redirect, http.ErrUseLastResponse) {
		t.Error("expected a trimmed base URL, the given clock and no redirects")
	}
}

func TestKeyErrors(t *testing.T) {
	t.Parallel()

	der := pkcs8(t, testKey(t))
	key := keyPEM("PRIVATE KEY", der)
	nonRSA := ed25519.NewKeyFromSeed(make([]byte, ed25519.SeedSize))
	encrypted := &pem.Block{Type: "PRIVATE KEY", Bytes: der, Headers: map[string]string{"Proc-Type": "4,ENCRYPTED"}}

	for name, data := range map[string][]byte{
		"invalid RSA":       keyPEM("RSA PRIVATE KEY", []byte(secretKey)),
		"invalid PKCS8":     keyPEM("PRIVATE KEY", []byte(secretKey)),
		"non-RSA":           keyPEM("PRIVATE KEY", pkcs8(t, nonRSA)),
		"encrypted header":  pem.EncodeToMemory(encrypted),
		"extra key":         bytes.Repeat(key, 2),
		"extra certificate": append(bytes.Clone(key), keyPEM("CERTIFICATE", der)...),
		"trailing data":     append(bytes.Clone(key), secretKey...),
		"wrong type":        keyPEM("PUBLIC KEY", der),
		"malformed":         []byte("invalid\n" + secretKey),
		"empty":             nil,
	} {
		path := keyFile(t, data)

		_, err := NewClient(Options{nil, nil, "", path, "", 0})
		if err == nil || err.Error() != "parse GitHub App RSA key "+path {
			t.Errorf("%s: expected a path-only parse error", name)
		}
	}

	dir := t.TempDir()
	missing := filepath.Join(dir, "missing.pem")

	for _, path := range []string{dir, missing} {
		_, err := NewClient(Options{nil, nil, "", path, "", 0})
		if err == nil || !strings.Contains(err.Error(), path) || errors.Is(err, fs.ErrNotExist) != (path == missing) {
			t.Fatal("expected a path-only read error with the correct cause")
		}
	}
}

func pkcs8(t *testing.T, key any) []byte {
	t.Helper()

	der, err := x509.MarshalPKCS8PrivateKey(key)
	noError(t, err)

	return der
}

func testKey(t *testing.T) *rsa.PrivateKey {
	t.Helper()

	key, err := rsa.GenerateKey(rand.Reader, 2048)
	noError(t, err)

	return key
}

func keyPEM(kind string, der []byte) []byte {
	return pem.EncodeToMemory(&pem.Block{Type: kind, Bytes: der, Headers: nil})
}

func keyFile(t *testing.T, data []byte) string {
	t.Helper()

	path := filepath.Join(t.TempDir(), "app.pem")
	noError(t, os.WriteFile(path, data, 0o600))

	return path
}

func noError(t *testing.T, err error) {
	t.Helper()

	if err != nil {
		t.Fatal(err)
	}
}
