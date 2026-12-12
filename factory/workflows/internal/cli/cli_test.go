// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"context"
	"net"
	"net/http"
	"strings"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/cli"
)

const (
	versionLeaf = "version"
	serveLeaf   = "serve"
	bogusLeaf   = "bogus"
	usage       = "usage: tbhbdev-workflows serve|version|version-check|build-worker"
)

func noEnv(string) string { return "" }

func jsonEnv(key string) string {
	if key == "TBHBDEV_OUTPUT" {
		return "json"
	}

	return ""
}

func run(ctx context.Context, args ...string) (int, string) {
	code, stdout, stderr := runWithEnv(ctx, noEnv, args...)

	return code, stdout + stderr
}

func runWithEnv(ctx context.Context, getenv func(string) string, args ...string) (int, string, string) {
	var stdout, stderr bytes.Buffer

	code := cli.Run(ctx, args, &stdout, &stderr, getenv)

	return code, stdout.String(), stderr.String()
}

// TestLeafExitCodes runs each leaf and checks its exit code.
func TestLeafExitCodes(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name string
		args []string
		want int
	}{
		{versionLeaf, []string{versionLeaf}, 0},
		{"version with a bad flag", []string{versionLeaf, "--nope"}, 2},
		{"root with a bad flag", []string{"--bogus"}, 2},
		{"no leaf", []string{}, 2},
		{"unknown leaf", []string{bogusLeaf}, 2},
	}

	for _, leaf := range tests {
		t.Run(leaf.name, func(t *testing.T) {
			t.Parallel()

			code, out := run(t.Context(), leaf.args...)
			if code != leaf.want {
				t.Fatalf("exit %d, want %d: %s", code, leaf.want, out)
			}
		})
	}
}

// TestBareRunReportsUsage checks that a bare run exits 2 with the usage diagnostic and writes no result.
func TestBareRunReportsUsage(t *testing.T) {
	t.Parallel()

	var stdout, stderr bytes.Buffer

	code := cli.Run(t.Context(), []string{}, &stdout, &stderr, noEnv)
	if code != 2 {
		t.Fatalf("exit %d, want 2: %s", code, stderr.String())
	}

	if stdout.Len() != 0 {
		t.Fatalf("stdout %q, want empty", stdout.String())
	}

	if !strings.Contains(stderr.String(), usage) {
		t.Fatalf("stderr %q lacks the usage diagnostic", stderr.String())
	}
}

func TestBuildWorkerRequiresRunRequest(t *testing.T) {
	t.Parallel()

	code, out := run(t.Context(), "build-worker")
	if code != 2 || !strings.Contains(out, "--run-request is required") {
		t.Fatalf("build-worker exit %d, output %q, want missing run request", code, out)
	}
}

// TestOrdinaryFailureExitsOne checks that a failure that is not a usage error exits 1.
func TestOrdinaryFailureExitsOne(t *testing.T) {
	t.Parallel()

	getenv := func(key string) string {
		if key == "TBHBDEV_OUTPUT" {
			return "bogus"
		}

		return ""
	}

	var stdout, stderr bytes.Buffer

	code := cli.Run(t.Context(), []string{versionLeaf}, &stdout, &stderr, getenv)
	if code != 1 {
		t.Fatalf("exit %d, want 1: %s%s", code, stdout.String(), stderr.String())
	}
}

// TestVersionModes checks that the version leaf writes plain text by default and JSON on request.
func TestVersionModes(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name string
		want string
		args []string
	}{
		{"plain", "dev\n", []string{versionLeaf}},
		{"json", "{\"version\":\"dev\"}\n", []string{versionLeaf, "--json"}},
	}

	for _, mode := range tests {
		t.Run(mode.name, func(t *testing.T) {
			t.Parallel()

			code, out := run(t.Context(), mode.args...)
			if code != 0 || out != mode.want {
				t.Fatalf("exit %d, output %q, want exit 0 and %q", code, out, mode.want)
			}
		})
	}
}

// TestEnvironmentOutputMode checks that TBHBDEV_OUTPUT selects the mode of results and failure diagnostics.
func TestEnvironmentOutputMode(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name       string
		wantStdout string
		wantStderr string
		args       []string
		wantCode   int
	}{
		{"result", "{\"version\":\"dev\"}\n", "", []string{versionLeaf}, 0},
		{
			"diagnostic",
			"",
			"{\"code\":\"failure\",\"exit_class\":1,\"hint\":\"\",\"message\":" +
				"\"tbhbdev-workflows: unknown leaf \\\"bogus\\\": " + usage + "\"}\n",
			[]string{bogusLeaf},
			2,
		},
	}

	for _, mode := range tests {
		t.Run(mode.name, func(t *testing.T) {
			t.Parallel()

			code, stdout, stderr := runWithEnv(t.Context(), jsonEnv, mode.args...)
			if code != mode.wantCode || stdout != mode.wantStdout || stderr != mode.wantStderr {
				t.Fatalf("exit %d, stdout %q, stderr %q, want exit %d, %q and %q",
					code, stdout, stderr, mode.wantCode, mode.wantStdout, mode.wantStderr)
			}
		})
	}
}

// TestPlainDiagnostic checks that a terminal failure is one plain line on stderr and nothing on stdout.
func TestPlainDiagnostic(t *testing.T) {
	t.Parallel()

	code, stdout, stderr := runWithEnv(t.Context(), noEnv, bogusLeaf)
	want := "tbhbdev-workflows: unknown leaf \"bogus\": " + usage + "\n"

	if code != 2 || stdout != "" || stderr != want {
		t.Fatalf("exit %d, stdout %q, stderr %q, want exit 2, empty stdout and %q", code, stdout, stderr, want)
	}
}

// TestServeAnswersTheVersionCheckThenDrains requests /version of a running serve, cancels the context as a signal
// would, and expects exit 0 within the drain deadline.
func TestServeAnswersTheVersionCheckThenDrains(t *testing.T) {
	t.Parallel()

	addr := freeAddr(t)

	ctx, stop := context.WithCancel(t.Context())
	defer stop()

	exited := make(chan int, 1)

	go func() {
		code, _ := run(ctx, serveLeaf, "--listen", addr)
		exited <- code
	}()

	deadline := time.Now().Add(30 * time.Second)

	for {
		req, reqErr := http.NewRequestWithContext(t.Context(), http.MethodGet, "http://"+addr+"/version", nil)
		if reqErr != nil {
			t.Fatalf("build request: %v", reqErr)
		}

		resp, doErr := http.DefaultClient.Do(req)
		if doErr == nil {
			_ = resp.Body.Close()

			if resp.StatusCode == http.StatusOK {
				break
			}
		}

		if time.Now().After(deadline) {
			t.Fatalf("serve never answered /version: %v", doErr)
		}

		time.Sleep(50 * time.Millisecond)
	}

	stop()

	select {
	case code := <-exited:
		if code != 0 {
			t.Fatalf("serve exited %d after the signal, want 0", code)
		}
	case <-time.After(30 * time.Second):
		t.Fatal("serve did not exit within 30 seconds of the signal")
	}
}

func freeAddr(t *testing.T) string {
	t.Helper()

	var lc net.ListenConfig

	listener, err := lc.Listen(t.Context(), "tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatalf("reserve a port: %v", err)

		return ""
	}

	addr := listener.Addr().String()

	err = listener.Close()
	if err != nil {
		t.Fatalf("release the port: %v", err)
	}

	return addr
}
