// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Command workflow-worker runs Temporal workflows for the event gateway.
package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"io"
	"log/slog"
	"os"
	"os/signal"
	"syscall"
	"time"

	"go.temporal.io/sdk/activity"
	"go.temporal.io/sdk/worker"
	"go.temporal.io/sdk/workflow"

	sdk "go.temporal.io/sdk/client"
)

const (
	pingWorkflow   = "ping"
	echoActivity   = "echo"
	echoTimeout    = 10 * time.Second
	dialInfoWindow = 5 * time.Second
)

var errUsage = errors.New("usage: workflow-worker [-address HOST:PORT] [-namespace NAME] [-task-queue NAME]")

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	logger := slog.New(slog.NewJSONHandler(os.Stderr, nil))
	err := run(ctx, logger, os.Args[1:])

	stop()

	if err != nil {
		logger.ErrorContext(ctx, "workflow worker stopped", "error", err)
		os.Exit(1)
	}
}

// run serves the task queue until the context ends, then stops the worker.
func run(ctx context.Context, logger *slog.Logger, args []string) error {
	flags := flag.NewFlagSet("workflow-worker", flag.ContinueOnError)
	// Flag parsing errors can quote argument values.
	flags.SetOutput(io.Discard)

	address := flags.String("address", "localhost:7233", "Temporal frontend address")
	namespace := flags.String("namespace", "workflows", "Temporal namespace")
	taskQueue := flags.String("task-queue", "coordination", "task queue to poll")

	if flags.Parse(args) != nil || flags.NArg() != 0 {
		return errUsage
	}

	//nolint:exhaustruct_v5 // The SDK defaults cover the unlisted options.
	options := sdk.Options{HostPort: *address, Namespace: *namespace, Logger: nil}
	options.ConnectionOptions.GetSystemInfoTimeout = dialInfoWindow

	rpc, err := sdk.DialContext(ctx, options)
	if err != nil {
		return fmt.Errorf("dial Temporal at %s: %w", *address, err)
	}
	defer rpc.Close()

	//nolint:exhaustruct_v5 // The SDK defaults cover the unlisted options.
	poller := worker.New(rpc, *taskQueue, worker.Options{})
	poller.RegisterWorkflowWithOptions(ping, workflow.RegisterOptions{Name: pingWorkflow})
	poller.RegisterActivityWithOptions(echo, activity.RegisterOptions{Name: echoActivity})

	err = poller.Start()
	if err != nil {
		return fmt.Errorf("start worker on %s: %w", *taskQueue, err)
	}

	logger.InfoContext(ctx, "workflow worker started", "address", *address,
		"namespace", *namespace, "task_queue", *taskQueue)

	<-ctx.Done()
	poller.Stop()
	logger.InfoContext(context.WithoutCancel(ctx), "workflow worker stopped")

	return nil
}

// ping returns its input through the echo activity.
func ping(ctx workflow.Context, input string) (string, error) {
	//nolint:exhaustruct_v5 // The activity needs only its timeout.
	ctx = workflow.WithActivityOptions(ctx, workflow.ActivityOptions{StartToCloseTimeout: echoTimeout})

	var out string

	err := workflow.ExecuteActivity(ctx, echoActivity, input).Get(ctx, &out)
	if err != nil {
		return "", fmt.Errorf("echo activity: %w", err)
	}

	return out, nil
}

func echo(_ context.Context, input string) (string, error) {
	return input, nil
}
