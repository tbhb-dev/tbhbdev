// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main_test

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"strconv"
	"testing"
	"time"

	"github.com/rogpeppe/go-internal/testscript"
	"go.tbhb.dev/tbhbdev/factory/support/testkit"
)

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

// pki writes root.pem and, for the host h, three state folders: valid, expired
// and wrong. The leaf of wrong is signed by a root that root.pem does not hold.
func pki(script *testscript.TestScript, neg bool, args []string) {
	if neg || len(args) != 0 {
		script.Fatalf("usage: pki")
	}

	var uri url.URL

	uri.Scheme, uri.Host, uri.Path = "spiffe", "host-health", "/host/h"

	issue := func(parent *testkit.Cert, life time.Duration) testkit.Cert {
		cert, err := testkit.IssueCert(parent, &uri, life)
		script.Check(err)

		return cert
	}

	hour := time.Hour
	root, other := issue(nil, hour), issue(nil, hour)

	script.Check(os.WriteFile(script.MkAbs("root.pem"), root.CertPEM(), 0o600))

	for name, leaf := range map[string]testkit.Cert{
		"valid":   issue(&root, hour),
		"expired": issue(&root, -time.Minute),
		"wrong":   issue(&other, hour),
	} {
		keyPEM, err := leaf.KeyPEM()
		script.Check(err)
		script.Check(os.MkdirAll(script.MkAbs(name), 0o700))
		script.Check(os.WriteFile(script.MkAbs(name+"/client.crt"), leaf.CertPEM(), 0o600))
		script.Check(os.WriteFile(script.MkAbs(name+"/client.key"), keyPEM, 0o600))
	}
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
		err := testkit.Setup(env)
		if err != nil {
			return fmt.Errorf("set up the shared environment: %w", err)
		}

		env.Setenv("HEALTH", testkit.FreeAddress(t))
		env.Setenv("CLOSED", testkit.FreeAddress(t))
		env.Setenv("BIN", testkit.LinkedBinary("HOST_HEALTH_BINARY"))

		busy, err := testkit.HoldAddress(env)
		if err != nil {
			return fmt.Errorf("hold an address: %w", err)
		}

		env.Setenv("BUSY", busy)

		return nil
	}

	testscript.Run(t, params)
}
