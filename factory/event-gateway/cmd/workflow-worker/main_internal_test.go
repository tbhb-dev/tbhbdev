// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// cspell:words devserver runfile runfiles

//nolint:exhaustruct_v5 // Fixtures use SDK defaults for unrelated options.
package main

import (
	"bytes"
	"context"
	"errors"
	"log/slog"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	sdk "go.temporal.io/sdk/client"
)

const (
	devNamespace = "default"
	devQueue     = "ping-test"
)

func check(t *testing.T, err error) {
	t.Helper()

	if err != nil {
		t.Fatal(err)
	}
}

func temporalCLI(t *testing.T) string {
	t.Helper()

	key := os.Getenv("TEMPORAL_CLI")
	if key == "" {
		t.Fatal("TEMPORAL_CLI is missing; run the test with its Bazel runfiles")
	}

	manifest := os.Getenv("RUNFILES_MANIFEST_FILE")
	if manifest == "" {
		dir := os.Getenv("RUNFILES_DIR")
		if dir == "" {
			t.Fatal("Temporal CLI runfile requires RUNFILES_DIR or RUNFILES_MANIFEST_FILE")
		}

		return filepath.Join(dir, filepath.FromSlash(key))
	}

	//nolint:gosec // Bazel supplies the path to its runfiles manifest.
	data, err := os.ReadFile(manifest)
	check(t, err)

	for line := range strings.SplitSeq(string(data), "\n") {
		if escaped, ok := strings.CutPrefix(line, " "); ok {
			line = strings.NewReplacer(`\n`, "\n", `\b`, `\`).Replace(escaped)
		}

		if target, ok := strings.CutPrefix(strings.TrimSuffix(line, "\r"), key+" "); ok {
			return filepath.FromSlash(target)
		}
	}

	t.Fatalf("Temporal CLI runfile %q missing from %s", key, manifest)

	return ""
}

// freeAddress returns a loopback address that nothing listens on.
func freeAddress(t *testing.T) (string, string, string) {
	t.Helper()

	var listen net.ListenConfig

	listener, err := listen.Listen(t.Context(), "tcp", "127.0.0.1:0")
	check(t, err)

	address := listener.Addr().String()
	host, port, err := net.SplitHostPort(address)
	check(t, err)
	check(t, listener.Close())

	return address, host, port
}

// startDevServer runs a per-test Temporal dev server on a free port.
func startDevServer(t *testing.T) string {
	t.Helper()

	address, host, port := freeAddress(t)

	// Cleanup stops the worker before killing the server.
	//nolint:gosec // The executable is the pinned Bazel runfile.
	cmd := exec.CommandContext(context.WithoutCancel(t.Context()), temporalCLI(t), "server", "start-dev",
		"--ip", host, "--port", port, "--headless", "--log-level", "error", "--namespace", devNamespace)

	var output bytes.Buffer

	cmd.Stdout, cmd.Stderr = &output, &output
	check(t, cmd.Start())

	exited := make(chan error, 1)

	go func() { exited <- cmd.Wait() }()

	t.Cleanup(func() {
		_ = cmd.Process.Kill()
		<-exited
	})

	ctx, cancel := context.WithTimeout(t.Context(), 45*time.Second)
	defer cancel()

	options := sdk.Options{HostPort: address, Namespace: devNamespace}
	options.ConnectionOptions.GetSystemInfoTimeout = time.Second

	for {
		rpc, err := sdk.DialContext(ctx, options)
		if err == nil {
			rpc.Close()

			return address
		}

		select {
		case exitErr := <-exited:
			t.Fatalf("Temporal dev server exited before readiness: %v\n%s", exitErr, &output)
		case <-ctx.Done():
			t.Fatalf("Temporal dev server at %s was not ready: %v\n%s", address, err, &output)
		case <-time.After(100 * time.Millisecond):
		}
	}
}

func TestPingWorkflowEndToEnd(t *testing.T) {
	t.Parallel()

	address := startDevServer(t)
	ctx, stop := context.WithCancel(t.Context())
	done := make(chan error, 1)

	go func() {
		done <- run(ctx, slog.New(slog.DiscardHandler),
			[]string{"-address", address, "-namespace", devNamespace, "-task-queue", devQueue})
	}()

	rpc, err := sdk.DialContext(t.Context(), sdk.Options{HostPort: address, Namespace: devNamespace})
	check(t, err)
	t.Cleanup(rpc.Close)

	resultCtx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()

	execution, err := rpc.ExecuteWorkflow(resultCtx, sdk.StartWorkflowOptions{
		ID: "ping-hello", TaskQueue: devQueue,
	}, pingWorkflow, "hello")
	check(t, err)

	var got string

	check(t, execution.Get(resultCtx, &got))

	if got != "hello" {
		t.Fatalf("ping returned %q, want %q", got, "hello")
	}

	// A cancelled context stops the worker and run returns without error.
	stop()
	check(t, <-done)
}

func TestRunDialFailureNamesAddress(t *testing.T) {
	t.Parallel()

	address, _, _ := freeAddress(t)

	err := run(t.Context(), slog.New(slog.DiscardHandler), []string{"-address", address})
	if err == nil || !strings.Contains(err.Error(), address) {
		t.Fatalf("run returned %v, want an error naming %s", err, address)
	}
}

func TestRunUsageErrors(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{{"-bogus"}, {"extra"}} {
		err := run(t.Context(), slog.New(slog.DiscardHandler), args)
		if !errors.Is(err, errUsage) {
			t.Fatalf("run(%v) returned %v, want usage error", args, err)
		}
	}
}
