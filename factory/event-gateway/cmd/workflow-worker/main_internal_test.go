// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"errors"
	"log/slog"
	"strings"
	"testing"
	"time"

	sdk "go.temporal.io/sdk/client"

	"github.com/tbhb-dev/tbhbdev/factory/event-gateway/internal/devserver"
)

const devQueue = "ping-test"

func clientOptions(address string) sdk.Options {
	var options sdk.Options

	options.HostPort, options.Namespace = address, devserver.Namespace

	return options
}

func check(t *testing.T, err error) {
	t.Helper()

	if err != nil {
		t.Fatal(err)
	}
}

func TestPingWorkflowEndToEnd(t *testing.T) {
	t.Parallel()

	address, _ := devserver.Start(t)
	ctx, stop := context.WithCancel(t.Context())
	done := make(chan error, 1)

	go func() {
		done <- run(ctx, slog.New(slog.DiscardHandler),
			[]string{"-address", address, "-namespace", devserver.Namespace, "-task-queue", devQueue})
	}()

	rpc, err := sdk.DialContext(t.Context(), clientOptions(address))
	check(t, err)
	t.Cleanup(rpc.Close)

	resultCtx, cancel := context.WithTimeout(t.Context(), 30*time.Second)
	defer cancel()

	execution, err := rpc.ExecuteWorkflow(resultCtx, startOptions(), "ping", "hello")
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

	address := devserver.FreeAddress(t)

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

func startOptions() sdk.StartWorkflowOptions {
	var options sdk.StartWorkflowOptions

	options.ID, options.TaskQueue = "ping-hello", devQueue

	return options
}
