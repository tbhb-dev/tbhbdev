// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main_test

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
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
func exitcode(ctx context.Context, script *testscript.TestScript, neg bool, args []string) {
	if neg || len(args) < 2 {
		script.Fatalf("usage: exitcode CODE COMMAND [ARG...]")
	}

	want, err := strconv.Atoi(args[0])
	script.Check(err)

	err = exec.CommandContext(ctx, args[1], args[2:]...).Run() //nolint:gosec // The script names the binary under test.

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

func TestScripts(t *testing.T) {
	t.Parallel()

	var params testscript.Params

	params.Dir = "testdata"
	params.Cmds = map[string]func(*testscript.TestScript, bool, []string){
		"exitcode": func(script *testscript.TestScript, neg bool, args []string) {
			exitcode(t.Context(), script, neg, args)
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
