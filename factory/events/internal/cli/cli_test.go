// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cli_test

import (
	"bytes"
	"context"
	"net"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/events/internal/cli"
)

const (
	drainDeadline = 30 * time.Second
	versionLeaf   = "version"
)

func noEnv(string) string { return "" }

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

func run(ctx context.Context, args ...string) (int, string) {
	var stdout, stderr bytes.Buffer

	code := cli.Run(ctx, args, &stdout, &stderr, noEnv)

	return code, stdout.String() + stderr.String()
}

// TestServeAnswersHealthThenDrains probes /healthz of a running serve, cancels the
// context as a signal would, and expects exit 0 within the drain deadline.
func TestServeAnswersHealthThenDrains(t *testing.T) {
	t.Parallel()

	addr := freeAddr(t)

	ctx, stop := context.WithCancel(t.Context())
	defer stop()

	exited := make(chan int, 1)

	go func() {
		code, _ := run(ctx, "serve", "--listen", addr)
		exited <- code
	}()

	deadline := time.Now().Add(drainDeadline)

	for {
		code, out := run(t.Context(), "healthcheck", "--listen", addr)
		if code == 0 {
			break
		}

		if time.Now().After(deadline) {
			t.Fatalf("serve never answered /healthz: exit %d: %s", code, out)
		}

		time.Sleep(50 * time.Millisecond)
	}

	stop()

	select {
	case code := <-exited:
		if code != 0 {
			t.Fatalf("serve exited %d after the signal, want 0", code)
		}
	case <-time.After(drainDeadline):
		t.Fatal("serve did not exit within 30 seconds of the signal")
	}
}

// TestLeafExitCodes runs each leaf and checks its exit code.
func TestLeafExitCodes(t *testing.T) {
	t.Parallel()

	closed := freeAddr(t)

	tests := []struct {
		name string
		args []string
		want int
	}{
		{versionLeaf, []string{versionLeaf}, 0},
		{"healthcheck without a service", []string{"healthcheck", "--listen", closed}, 1},
		{"serve with a bad flag", []string{"serve", "--nope"}, 1},
		{"no leaf", nil, 2},
		{"unknown leaf", []string{"bogus"}, 2},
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
