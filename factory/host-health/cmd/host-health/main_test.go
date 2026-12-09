// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main_test

import (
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
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"testing"
	"time"

	"github.com/rogpeppe/go-internal/testscript"
)

func freeAddress(t *testing.T) string {
	t.Helper()

	var listen net.ListenConfig

	listener, err := listen.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)

		return ""
	}

	defer listener.Close()

	return listener.Addr().String()
}

// exitcode runs a command and fails unless it exits with the given code.
func exitcode(script *testscript.TestScript, neg bool, args []string) {
	if neg || len(args) < 2 {
		script.Fatalf("usage: exitcode CODE COMMAND [ARG...]")
	}

	want, err := strconv.Atoi(args[0])
	script.Check(err)

	var cmd exec.Cmd

	cmd.Path, cmd.Args = args[1], args[1:]
	err = cmd.Run()

	var exitErr *exec.ExitError
	if !errors.As(err, &exitErr) || exitErr.ExitCode() != want {
		script.Fatalf("want exit code %d, got %v", want, err)
	}
}

// httpstatus polls a URL until it answers with the given status.
func httpstatus(ctx context.Context, script *testscript.TestScript, neg bool, args []string) {
	if neg || len(args) != 2 {
		script.Fatalf("usage: httpstatus URL STATUS")
	}

	var got string

	for range 300 {
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, args[0], nil)
		script.Check(err)

		resp, err := http.DefaultClient.Do(req)
		if err == nil {
			_ = resp.Body.Close()
			got = resp.Status

			if got[:3] == args[1] {
				return
			}
		}

		time.Sleep(100 * time.Millisecond)
	}

	script.Fatalf("%s: want status %s, got %q", args[0], args[1], got)
}

// issued is a certificate with its key.
type issued struct {
	cert *x509.Certificate
	key  *ecdsa.PrivateKey
}

// pki writes root.pem and, for the host h, three state folders: valid, expired
// and wrong. The leaf of wrong is signed by a root that root.pem does not hold.
func pki(script *testscript.TestScript, neg bool, args []string) {
	if neg || len(args) != 0 {
		script.Fatalf("usage: pki")
	}

	hour := time.Hour
	root, other := issue(script, nil, hour), issue(script, nil, hour)

	script.Check(os.WriteFile(script.MkAbs("root.pem"), pemOf("CERTIFICATE", root.cert.Raw), 0o600))

	for name, leaf := range map[string]issued{
		"valid":   issue(script, &root, hour),
		"expired": issue(script, &root, -time.Minute),
		"wrong":   issue(script, &other, hour),
	} {
		keyDER, err := x509.MarshalPKCS8PrivateKey(leaf.key)
		script.Check(err)
		script.Check(os.MkdirAll(script.MkAbs(name), 0o700))
		script.Check(os.WriteFile(script.MkAbs(name+"/client.crt"), pemOf("CERTIFICATE", leaf.cert.Raw), 0o600))
		script.Check(os.WriteFile(script.MkAbs(name+"/client.key"), pemOf("PRIVATE KEY", keyDER), 0o600))
	}
}

// issue makes a certificate for the host h that ends after life, signed by the
// parent, or self-signed without one.
func issue(script *testscript.TestScript, parent *issued, life time.Duration) issued {
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		script.Fatalf("make a key: %v", err)
	}

	var tmpl x509.Certificate

	tmpl.SerialNumber, tmpl.NotBefore, tmpl.NotAfter = big.NewInt(1), time.Now().Add(-2*time.Hour), time.Now().Add(life)
	tmpl.IsCA, tmpl.BasicConstraintsValid, tmpl.KeyUsage = parent == nil, true, x509.KeyUsageCertSign

	var uri url.URL

	uri.Scheme, uri.Host, uri.Path = "spiffe", "host-health", "/host/h"
	tmpl.URIs = []*url.URL{&uri}
	signer, signerKey := &tmpl, key

	if parent != nil {
		signer, signerKey = parent.cert, parent.key
	}

	der, err := x509.CreateCertificate(rand.Reader, &tmpl, signer, &key.PublicKey, signerKey)
	script.Check(err)

	cert, err := x509.ParseCertificate(der)
	script.Check(err)

	return issued{cert, key}
}

func pemOf(kind string, der []byte) []byte {
	return pem.EncodeToMemory(&pem.Block{Type: kind, Bytes: der, Headers: nil})
}

func TestScripts(t *testing.T) {
	t.Parallel()

	var params testscript.Params

	params.Dir = "testdata"
	params.Cmds = map[string]func(*testscript.TestScript, bool, []string){
		"pki": pki,
		"exitcode": func(script *testscript.TestScript, neg bool, args []string) {
			exitcode(script, neg, args)
		},
		"httpstatus": func(script *testscript.TestScript, neg bool, args []string) {
			httpstatus(t.Context(), script, neg, args)
		},
	}
	params.Setup = func(env *testscript.Env) error {
		env.Setenv("HEALTH", freeAddress(t))
		env.Setenv("CLOSED", freeAddress(t))
		env.Setenv("BIN", filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("HOST_HEALTH_BINARY")))

		var listen net.ListenConfig

		busy, err := listen.Listen(t.Context(), "tcp", "127.0.0.1:0")
		if err != nil {
			return fmt.Errorf("listen: %w", err)
		}

		env.Setenv("BUSY", busy.Addr().String())
		env.Defer(func() { _ = busy.Close() })

		return nil
	}

	testscript.Run(t, params)
}
