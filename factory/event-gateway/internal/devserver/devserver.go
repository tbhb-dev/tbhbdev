// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// cspell:words devserver runfile runfiles

// Package devserver runs a per-test Temporal dev server from the pinned CLI.
package devserver

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	sdk "go.temporal.io/sdk/client"
)

const (
	readyTimeout = 45 * time.Second
	readyPoll    = 100 * time.Millisecond
)

// Namespace is the namespace the dev server creates.
const Namespace = "default"

func cli(t *testing.T) string {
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

func check(t *testing.T, err error) {
	t.Helper()

	if err != nil {
		t.Fatalf("Temporal dev server: %v", err)
	}
}

// FreeAddress returns a loopback address that nothing listens on.
func FreeAddress(t *testing.T) string {
	t.Helper()

	var listen net.ListenConfig

	listener, err := listen.Listen(t.Context(), "tcp", "127.0.0.1:0")
	check(t, err)

	address := listener.Addr().String()
	check(t, listener.Close())

	return address
}

// Start runs a dev server on a free port and returns its address and a
// function that stops it. The server stops with the test as well.
func Start(t *testing.T) (string, func()) {
	t.Helper()

	address := FreeAddress(t)
	host, port, splitErr := net.SplitHostPort(address)
	check(t, splitErr)

	// Cleanup stops the worker before killing the server.
	processCtx := context.WithoutCancel(t.Context())
	//nolint:gosec // The executable is the pinned Bazel runfile.
	cmd := exec.CommandContext(processCtx, cli(t), "server", "start-dev",
		"--ip", host, "--port", port, "--headless", "--log-level", "error", "--namespace", Namespace)

	var output bytes.Buffer

	cmd.Stdout, cmd.Stderr = &output, &output

	startErr := cmd.Start()
	if startErr != nil {
		t.Fatalf("start Temporal CLI runfile %q: %v", cmd.Path, startErr)
	}

	exited := make(chan error, 1)

	go func() {
		exited <- cmd.Wait()

		close(exited)
	}()

	stopServer := sync.OnceValue(func() error {
		var exitErr, killErr error

		select {
		case exitErr = <-exited:
		default:
			killErr = cmd.Process.Kill()

			const stopTimeout = 5 * time.Second

			// Wait can reap the process between the exit check and Kill.
			select {
			case exitErr = <-exited:
			case <-time.After(stopTimeout):
				return fmt.Errorf("dev server did not exit within %s: %w",
					stopTimeout, errors.Join(context.DeadlineExceeded, killErr))
			}
		}

		if exitErr != nil && cmd.ProcessState == nil {
			return fmt.Errorf("wait for Temporal dev server: %w", errors.Join(exitErr, killErr))
		}

		return nil
	})
	stop := func() {
		t.Helper()
		check(t, stopServer())
	}
	t.Cleanup(stop)

	ctx, cancel := context.WithTimeout(t.Context(), readyTimeout)
	defer cancel()

	ticker := time.NewTicker(readyPoll)
	defer ticker.Stop()

	var options sdk.Options

	options.HostPort, options.Namespace = address, Namespace
	options.ConnectionOptions.GetSystemInfoTimeout = time.Second

	for {
		rpc, dialErr := sdk.DialContext(ctx, options)
		if dialErr == nil {
			rpc.Close()

			return address, stop
		}

		select {
		case exitErr := <-exited:
			t.Fatalf("Temporal dev server exited before readiness: %v\n%s", exitErr, &output)
		case <-ctx.Done():
			stop()
			t.Fatalf("Temporal dev server at %s was not ready: %v\n%s", address, dialErr, &output)
		case <-ticker.C:
		}
	}
}
