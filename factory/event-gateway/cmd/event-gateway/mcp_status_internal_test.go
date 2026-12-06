// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/coder/websocket"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

func startServedMCPClient(t *testing.T) (*mcp.ClientSession, chan *jsonrpc.Request) {
	t.Helper()

	ctx, cancel := context.WithTimeout(context.WithoutCancel(t.Context()), mcpTestTimeout)
	t.Cleanup(cancel)

	serverIn, clientOut := mcpTestPipe(t)
	clientIn, serverOut := mcpTestPipe(t)
	stopped := make(chan error, 1)

	go func() { stopped <- serveMCP(ctx, slog.DiscardHandler, serverIn, serverOut) }()

	notifications := make(chan *jsonrpc.Request, liveTestBuffer)
	impl := new(mcp.Implementation)
	impl.Name, impl.Version = claudeCodeClient, version
	opts := new(mcp.ClientOptions)
	opts.Logger = slog.New(slog.DiscardHandler)
	client := mcp.NewClient(impl, opts)
	ioTransport := &mcp.IOTransport{Reader: clientIn, Writer: clientOut, MaxLineLength: 0}
	capture := captureMCPTransport{transport: ioTransport, notifications: notifications, logs: nil}
	session, err := client.Connect(ctx, capture, nil)
	checkError(t, err)
	t.Cleanup(func() {
		checkError(t, session.Close())

		// Closing the client can land while the server writes a notice; that write reports a closed pipe.
		stopErr := <-stopped
		if !errors.Is(stopErr, io.ErrClosedPipe) {
			checkError(t, stopErr)
		}
	})

	return session, notifications
}

func callDeliveryStatus(t *testing.T, session *mcp.ClientSession) (checkDeliveryResult, string) {
	t.Helper()

	res := callMCPTool(t, session, checkDeliveryTool, "")
	checkEqual(t, res.IsError, false)

	raw, err := json.Marshal(res.StructuredContent)
	checkError(t, err)

	return sessionJSON[checkDeliveryResult](raw), string(raw)
}

func waitChannelNotice(ctx context.Context, t *testing.T, notifications <-chan *jsonrpc.Request) channelNotice {
	t.Helper()

	params := waitLiveNotification(ctx, t, notifications)
	checkEqual(t, params.Meta[channelProviderKey] == mcpServerName && params.Meta[channelEventKey] == "notice", true)

	return sessionJSON[channelNotice]([]byte(params.Content))
}

func checkRFC3339(t *testing.T, value string) {
	t.Helper()

	_, err := time.Parse(time.RFC3339, value)
	checkError(t, err)
}

func TestMCPCheckDeliveryStatusLiveGateway(t *testing.T) {
	ctx, cancel := context.WithTimeout(t.Context(), mcpTestTimeout)
	defer cancel()

	store := testStore(t, retention)
	hook, opened := testWebhook(t, store, defaultBodyCap), make(chan struct{}, liveTestBuffer)
	observed := store
	observed.stream = sessionOpeningStream{Stream: store.stream, publish: func() { opened <- struct{}{} }}
	server, stateDir := sessionReplayServer(t, observed), t.TempDir()

	t.Setenv(mcpStateHomeEnv, stateDir)
	setMCPStateKeys(t, [3]string{mcpStateTestKey, "", ""})
	t.Setenv(gatewayURLEnv, server.URL+sessionPath)
	t.Setenv(gatewayTokenEnv, readFixture)

	session, notifications := startServedMCPClient(t)
	waitLiveSignal(ctx, t, opened, "initial gateway connection")
	checkEqual(t, callMCPTool(t, session, subscribeTool, pushSubscription).IsError, false)
	waitLiveSignal(ctx, t, opened, "subscribe redial")

	publishSessionEvent(t, hook, pushEvent, "before-check")
	checkEqual(t, waitLiveNotification(ctx, t, notifications).Meta["delivery"], "before-check")

	view, raw := callDeliveryStatus(t, session)
	checkEqual(t, strings.Contains(raw, readFixture), false)
	checkEqual(t, view.ClientVersion, version)
	checkEqual(t, view.ConnectionState, "connected")
	checkEqual(t, view.Subscriptions == 1 && view.Cursor != nil && *view.Cursor >= 1 && view.Persistence, true)
	checkEqual(t, strings.HasPrefix(view.StateFile, stateDir) && filepath.Ext(view.StateFile) == ".json", true)
	checkRFC3339(t, view.ConnectedSince)
}

func TestMCPCheckDeliveryStatusUnconfiguredAndStopped(t *testing.T) {
	ctx, cancel := context.WithTimeout(t.Context(), mcpTestTimeout)
	defer cancel()

	setMCPStateKeys(t, [3]string{})
	t.Setenv(gatewayURLEnv, "")
	t.Setenv(gatewayTokenEnv, "")

	session, _ := startServedMCPClient(t)
	view, _ := callDeliveryStatus(t, session)
	checkEqual(t, view.ConnectionState, "not_configured")
	checkEqual(t, !view.Persistence && view.StateFile == "", true)

	closedServer, _ := fakeMCPGateway(t, []int{http.StatusServiceUnavailable}, nil)
	closedServer.Close()
	t.Setenv(gatewayURLEnv, closedServer.URL+sessionPath)
	t.Setenv(gatewayTokenEnv, mcpFixture)

	session, _ = startServedMCPClient(t)
	view, _ = callDeliveryStatus(t, session)
	checkEqual(t, view.ConnectionState, "disconnected")
	checkEqual(t, view.DisconnectedSince, "")

	var connections atomic.Int32

	server, _ := fakeMCPGateway(t, []int{http.StatusSwitchingProtocols}, func(conn *websocket.Conn) {
		if connections.Add(1) == 1 {
			receiveGatewayHello(ctx, t, conn, "", "")
			checkError(t, conn.Write(ctx, websocket.MessageText, []byte(`{"type":"hello","subscriptions":0}`)))
		}
	})
	t.Setenv(gatewayURLEnv, server.URL+sessionPath)

	session, notifications := startServedMCPClient(t)
	lost := waitChannelNotice(ctx, t, notifications)
	checkEqual(t, lost.Level == channelWarning && strings.HasPrefix(lost.Text, lostNoticePrefix), true)
	server.Close()

	view, _ = callDeliveryStatus(t, session)
	checkEqual(t, view.ConnectionState, gatewayStateDisconnected)
	checkRFC3339(t, view.DisconnectedSince)
}

func TestMCPGatewayOutageAndReconnectNotice(t *testing.T) {
	ctx, cancel := context.WithTimeout(t.Context(), mcpTestTimeout)
	defer cancel()

	setMCPStateKeys(t, [3]string{})
	t.Setenv(gatewayTokenEnv, mcpFixture)

	var connections atomic.Int32

	server, _ := fakeMCPGateway(t, []int{http.StatusSwitchingProtocols}, func(conn *websocket.Conn) {
		receiveGatewayHello(ctx, t, conn, "", "")
		checkError(t, conn.Write(ctx, websocket.MessageText, []byte(`{"type":"hello","subscriptions":0}`)))

		if connections.Add(1) > 1 {
			<-ctx.Done()
		}
	})
	t.Setenv(gatewayURLEnv, server.URL+sessionPath)

	session, notifications := startServedMCPClient(t)
	lost := waitChannelNotice(ctx, t, notifications)
	checkEqual(t, strings.HasPrefix(lost.Text, lostNoticePrefix), true)

	reconnected := waitChannelNotice(ctx, t, notifications)
	checkEqual(t, reconnected.Level == "info" && strings.HasPrefix(reconnected.Text, reconnectedNoticePrefix), true)

	view, _ := callDeliveryStatus(t, session)
	checkEqual(t, view.ConnectionState == gatewayStateConnected && view.LastOutage != nil, true)
	checkRFC3339(t, view.LastOutage.Start)
	checkRFC3339(t, view.LastOutage.End)

	duration, err := time.ParseDuration(view.LastOutage.Duration)
	checkError(t, err)
	checkEqual(t, duration > 0 && strings.Contains(reconnected.Text, view.LastOutage.Duration), true)
	checkEqual(t, strings.Contains(reconnected.Text, view.LastOutage.Start), true)
}

func TestMCPCheckDeliveryStatusMissingSettings(t *testing.T) {
	t.Setenv(gatewayURLEnv, "")

	setMCPStateKeys(t, [3]string{})

	tokenFile := filepath.Join(t.TempDir(), "token")
	checkError(t, os.WriteFile(tokenFile, []byte(readFixture+"\n"), 0o600))

	emptyFile := filepath.Join(t.TempDir(), "empty")
	checkError(t, os.WriteFile(emptyFile, []byte(" \n"), 0o600))

	for _, test := range []struct{ name, url, token, file, reason string }{
		{"endpoint", "", mcpFixture, "", "EVENT_GATEWAY_URL is not set."},
		{"endpoint with file", "", "", tokenFile, "EVENT_GATEWAY_URL is not set."},
		{
			"token", insecureGatewayURL, "", "",
			"Neither EVENT_GATEWAY_TOKEN nor EVENT_GATEWAY_TOKEN_FILE is set.",
		},
		{
			"file", insecureGatewayURL, "", filepath.Join(t.TempDir(), "missing"),
			"EVENT_GATEWAY_TOKEN_FILE cannot be read or is empty.",
		},
		{
			"empty file", insecureGatewayURL, "", emptyFile,
			"EVENT_GATEWAY_TOKEN_FILE cannot be read or is empty.",
		},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Setenv(gatewayURLEnv, test.url)
			t.Setenv(gatewayTokenEnv, test.token)
			t.Setenv(gatewayTokenFileEnv, test.file)

			ctx, cancel := context.WithTimeout(t.Context(), mcpTestTimeout)
			defer cancel()

			session, notifications := startServedMCPClient(t)
			notice := waitChannelNotice(ctx, t, notifications)
			checkEqual(t, notice.Level, channelWarning)
			checkEqual(t, notice.Text, "Gateway is not configured. "+test.reason)

			// Only the check_delivery self-test events may follow the one notice.
			view, raw := callDeliveryStatus(t, session)
			checkEqual(t, len(notifications), 2)
			checkEqual(t, view.ConnectionState, gatewayStateNotConfigured)
			checkEqual(t, view.Reason, test.reason)
			checkEqual(t, strings.Contains(raw+notice.Text, mcpFixture), false)
			checkEqual(t, strings.Contains(raw+notice.Text, readFixture), false)
		})
	}
}
