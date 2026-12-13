// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package testkit_test

import (
	"crypto/x509"
	"encoding/pem"
	"net"
	"net/url"
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/rogpeppe/go-internal/testscript"

	"go.tbhb.dev/tbhbdev/factory/support/testkit"
)

func TestIsolatedHome(t *testing.T) {
	t.Setenv("HOME", "/sentinel/home")

	home := testkit.IsolatedHome(t)
	if home == "/sentinel/home" || home == "" {
		t.Fatalf("IsolatedHome returned %q, want isolated temp directory", home)
	}

	envVars := map[string]string{
		"HOME":            home,
		"XDG_CACHE_HOME":  filepath.Join(home, ".cache"),
		"XDG_CONFIG_HOME": filepath.Join(home, ".config"),
		"XDG_DATA_HOME":   filepath.Join(home, ".local", "share"),
		"XDG_STATE_HOME":  filepath.Join(home, ".local", "state"),
	}

	for name, want := range envVars {
		if got := os.Getenv(name); got != want {
			t.Errorf("%s = %q, want %q", name, got, want)
		}

		info, err := os.Stat(want)
		if err != nil {
			t.Errorf("Stat(%q) for %s failed: %v", want, name, err)

			continue
		}

		if !info.IsDir() {
			t.Errorf("%q for %s is not a directory", want, name)
		}
	}
}

func TestNoTerminal(t *testing.T) {
	t.Setenv("TERM", "xterm-256color")
	t.Setenv("NO_COLOR", "")
	t.Setenv("COLORTERM", "truecolor")
	t.Setenv("FORCE_COLOR", "1")
	t.Setenv("CLICOLOR_FORCE", "1")

	testkit.NoTerminal(t)

	if got := os.Getenv("TERM"); got != "dumb" {
		t.Errorf("TERM = %q, want %q", got, "dumb")
	}

	if got := os.Getenv("NO_COLOR"); got != "1" {
		t.Errorf("NO_COLOR = %q, want %q", got, "1")
	}

	for _, name := range []string{"COLORTERM", "FORCE_COLOR", "CLICOLOR_FORCE"} {
		if got := os.Getenv(name); got != "" {
			t.Errorf("%s = %q, want empty string", name, got)
		}
	}
}

func TestRunScript(t *testing.T) {
	home, bin := t.TempDir(), t.TempDir()

	err := os.WriteFile(filepath.Join(home, "testkit-host-file"), []byte("host contents"), 0o600)
	if err != nil {
		t.Fatal(err)
	}

	err = os.Symlink("/bin/sh", filepath.Join(bin, "testkit-host-tool"))
	if err != nil {
		t.Fatal(err)
	}

	t.Setenv("HOME", home)
	t.Setenv("TESTKIT_HOST_SECRET", "host value")
	t.Setenv("PATH", bin+string(filepath.ListSeparator)+os.Getenv("PATH"))
	t.Setenv("TERM", "xterm-256color")

	testkit.RunScript(t, "testdata", func(env *testscript.Env) error {
		env.Setenv("TESTKIT_CUSTOM", "ok")

		return nil
	})
}

func TestFreeAddress(t *testing.T) {
	t.Parallel()

	addr := testkit.FreeAddress(t)

	var listen net.ListenConfig

	listener, err := listen.Listen(t.Context(), "tcp", addr)
	if err != nil {
		t.Fatalf("FreeAddress returned %q, which cannot be listened on: %v", addr, err)

		return
	}

	closeListener(t, listener)
}

func TestHoldAddress(t *testing.T) {
	t.Parallel()

	var held string

	testkit.RunScript(t, "testdata", func(env *testscript.Env) error {
		env.Setenv("TESTKIT_CUSTOM", "ok")

		var err error

		held, err = testkit.HoldAddress(env)
		if err != nil {
			t.Error(err)
		}

		return nil
	})

	var listen net.ListenConfig

	listener, err := listen.Listen(t.Context(), "tcp", held)
	if err != nil {
		t.Fatalf("HoldAddress did not release %q after the script: %v", held, err)

		return
	}

	closeListener(t, listener)
}

func TestLinkedBinary(t *testing.T) {
	t.Setenv("TEST_SRCDIR", "/runfiles")
	t.Setenv("TESTKIT_BINARY", "ws/bin/tool")

	if got, want := testkit.LinkedBinary("TESTKIT_BINARY"), "/runfiles/ws/bin/tool"; got != want {
		t.Errorf("LinkedBinary = %q, want %q", got, want)
	}
}

const spiffeHost = "example"

func TestIssueCert(t *testing.T) {
	t.Parallel()

	var uri url.URL

	uri.Scheme, uri.Host, uri.Path = "spiffe", spiffeHost, "/host/h"

	root, err := testkit.IssueCert(nil, &uri, time.Hour)
	if err != nil {
		t.Fatal(err)
	}

	leaf, err := testkit.IssueCert(&root, &uri, time.Hour)
	if err != nil {
		t.Fatal(err)
	}

	pool := x509.NewCertPool()
	pool.AddCert(root.Cert)

	var opts x509.VerifyOptions

	opts.Roots, opts.KeyUsages = pool, []x509.ExtKeyUsage{x509.ExtKeyUsageAny}

	_, err = leaf.Cert.Verify(opts)
	if err != nil {
		t.Errorf("leaf does not verify against its root: %v", err)
	}

	if len(leaf.Cert.URIs) != 1 || leaf.Cert.URIs[0].String() != uri.String() {
		t.Errorf("leaf URIs = %v, want [%s]", leaf.Cert.URIs, uri.String())
	}

	expired, err := testkit.IssueCert(&root, &uri, -time.Minute)
	if err != nil || time.Now().Before(expired.Cert.NotAfter) {
		t.Errorf("negative life gave NotAfter %v, err %v; want a past time", expired.Cert.NotAfter, err)
	}

	for _, data := range [][]byte{leaf.CertPEM(), mustKeyPEM(t, leaf)} {
		if block, _ := pem.Decode(data); block == nil {
			t.Errorf("not PEM: %q", data)
		}
	}
}

func closeListener(t *testing.T, listener net.Listener) {
	t.Helper()

	err := listener.Close()
	if err != nil {
		t.Error(err)
	}
}

func mustKeyPEM(t *testing.T, cert testkit.Cert) []byte {
	t.Helper()

	data, err := cert.KeyPEM()
	if err != nil {
		t.Fatal(err)
	}

	return data
}
