// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package e2e_test

import (
	"context"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"sync"
	"testing"
	"time"

	"github.com/nats-io/nats-server/v2/server"
	"github.com/nats-io/nats.go"
	"github.com/nats-io/nats.go/jetstream"
	"github.com/rogpeppe/go-internal/testscript"
	"github.com/stretchr/testify/require"
	"go.tbhb.dev/tbhbdev/factory/support/testkit"
	"go.temporal.io/sdk/testsuite"
	"go.temporal.io/sdk/worker"
	"go.temporal.io/sdk/workflow"

	"go.tbhb.dev/tbhbdev/factory/dispatcher/internal/cli"
)

func TestDispatcher(t *testing.T) {
	t.Parallel()

	var params testscript.Params

	params.Dir = "testdata"
	params.Setup = func(env *testscript.Env) error {
		err := testkit.Setup(env)
		if err != nil {
			return fmt.Errorf("set up dispatcher script: %w", err)
		}

		env.Setenv("BIN", testkit.LinkedBinary("DISPATCHER_BINARY"))
		env.Setenv("LISTEN", testkit.FreeAddress(t))

		return nil
	}
	params.Cmds = map[string]func(*testscript.TestScript, bool, []string){
		"healthy": func(script *testscript.TestScript, _ bool, args []string) {
			ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
			defer cancel()

			req, err := http.NewRequestWithContext(ctx, http.MethodGet, args[0], nil)
			script.Check(err)

			for ctx.Err() == nil {
				resp, probeErr := http.DefaultClient.Do(req)
				if probeErr == nil {
					script.Check(resp.Body.Close())

					if resp.StatusCode == http.StatusOK {
						return
					}
				}

				time.Sleep(20 * time.Millisecond)
			}

			script.Fatalf("%s did not answer with HTTP 200", args[0])
		},
	}

	testscript.Run(t, params)
}

func TestServeRedeliversUntilParkedAndStartsOnce(t *testing.T) {
	t.Parallel()

	listen := testkit.FreeAddress(t)
	ctx := t.Context()

	var options server.Options

	options.Host, options.Port, options.JetStream, options.StoreDir = "127.0.0.1", -1, true, t.TempDir()

	natsServer, err := server.NewServer(&options)
	require.NoError(t, err)

	go natsServer.Start()

	t.Cleanup(natsServer.Shutdown)
	require.True(t, natsServer.ReadyForConnections(5*time.Second))

	conn, err := nats.Connect(natsServer.ClientURL())
	require.NoError(t, err)
	t.Cleanup(conn.Close)

	bus, err := jetstream.New(conn)
	require.NoError(t, err)

	var stream jetstream.StreamConfig

	stream.Name, stream.Subjects = "EVENTS", []string{"events.>"}
	events, err := bus.CreateStream(ctx, stream)
	require.NoError(t, err)

	stream.Name, stream.Subjects, stream.MaxMsgSize = "PARKED", []string{"parked.>"}, 1

	parks, err := bus.CreateStream(ctx, stream)
	require.NoError(t, err)

	var dev testsuite.DevServerOptions

	dev.ExistingPath = filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEMPORAL_CLI"))

	temporal, err := testsuite.StartDevServer(ctx, dev)
	require.NoError(t, err)
	t.Cleanup(func() { require.NoError(t, temporal.Stop()) })

	rpc := temporal.Client()

	var workerOptions worker.Options

	poller := worker.New(rpc, "dispatcher-test", workerOptions)

	var registration workflow.RegisterOptions

	registration.Name = "Delivery"
	poller.RegisterWorkflowWithOptions(func(ctx workflow.Context, _ map[string]any) error {
		workflow.GetSignalChannel(ctx, "received").Receive(ctx, nil)

		return nil
	}, registration)
	require.NoError(t, poller.Start())
	t.Cleanup(poller.Stop)

	stop := startDispatcher(ctx, t, listen, natsServer.ClientURL(), temporal.FrontendHostPort())

	msg := nats.NewMsg("events.github.issues")
	msg.Header.Set("Event-Provider", "github")
	msg.Header.Set("Event-Name", "issues")
	msg.Header.Set("Event-Delivery", "github-1")
	msg.Data = []byte(`{"action":"opened"}`)

	_, publishErr := bus.PublishMsg(ctx, msg)
	require.NoError(t, publishErr)

	waitForDelivery(ctx, t, events, 0)

	run, describeErr := rpc.DescribeWorkflow(ctx, "received", "")
	require.NoError(t, describeErr)

	runID := run.RawResponse.GetWorkflowExecutionInfo().GetExecution().GetRunId()
	require.NoError(t, rpc.GetWorkflow(ctx, "received", runID).Get(ctx, nil))
	// Let the redelivery park the failed rule only after the workflow has closed.
	stream.MaxMsgSize = 0
	_, updateErr := bus.UpdateStream(ctx, stream)
	require.NoError(t, updateErr)
	waitForDelivery(ctx, t, events, 1)
	stop()

	// Discard the acknowledgment record while the original delivery remains stored.
	require.NoError(t, events.DeleteConsumer(ctx, "dispatcher"))
	startDispatcher(ctx, t, listen, natsServer.ClientURL(), temporal.FrontendHostPort())
	waitForDelivery(ctx, t, events, 1)

	replayed, describeErr := rpc.DescribeWorkflow(ctx, "received", "")
	require.NoError(t, describeErr)
	require.Equal(t, runID, replayed.RawResponse.GetWorkflowExecutionInfo().GetExecution().GetRunId())

	_, parkErr := parks.GetLastMsgForSubject(ctx, "parked.dispatcher.1.park")
	require.NoError(t, parkErr)
}

func startDispatcher(ctx context.Context, t *testing.T, listen, natsURL, temporalAddress string) func() {
	t.Helper()

	ctx, cancel := context.WithCancel(ctx)
	args := []string{"serve", "--listen=" + listen}
	env := map[string]string{
		"TBHBDEV_DISPATCHER_MODE":               "live",
		"TBHBDEV_DISPATCHER_RULES_FILE":         "testdata/routing.json",
		"TBHBDEV_DISPATCHER_NATS_URL":           natsURL,
		"TBHBDEV_DISPATCHER_TEMPORAL_ADDRESS":   temporalAddress,
		"TBHBDEV_DISPATCHER_TEMPORAL_NAMESPACE": "default",
		"TBHBDEV_DISPATCHER_TEMPORAL_QUEUE":     "dispatcher-test",
	}

	exited := make(chan int, 1)

	go func() {
		exited <- cli.Run(ctx, args, os.Stdout, os.Stderr, func(key string) string { return env[key] })
	}()

	stop := sync.OnceFunc(func() { cancel(); require.Zero(t, <-exited) })
	t.Cleanup(stop)

	return stop
}

func waitForDelivery(ctx context.Context, t *testing.T, events jetstream.Stream, ackFloor uint64) {
	t.Helper()
	require.Eventually(t, func() bool {
		consumer, err := events.Consumer(ctx, "dispatcher")
		if err != nil {
			return false
		}

		info := consumer.CachedInfo()

		return info.AckFloor.Stream == ackFloor && (ackFloor > 0 || info.NumRedelivered > 0)
	}, 8*time.Second, 25*time.Millisecond)
}
