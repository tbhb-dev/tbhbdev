// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"encoding/json"
	"log/slog"
	"net/http"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/coder/websocket"
	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type deliveryStatusView struct {
	LastOutage *struct {
		Start    string `json:"start"`
		End      string `json:"end"`
		Duration string `json:"duration"`
	} `json:"lastOutage"`
	Cursor            *uint64 `json:"cursor"`
	ConnectionState   string  `json:"connectionState"`
	ConnectedSince    string  `json:"connectedSince"`
	DisconnectedSince string  `json:"disconnectedSince"`
	StateFile         string  `json:"stateFile"`
	Subscriptions     int     `json:"subscriptions"`
	Persistence       bool    `json:"persistence"`
}

func startServedMCPClient(t *testing.T) (*mcp.ClientSession, chan *jsonrpc.Request) {
	t.Helper()

	ctx, cancel := context.WithTimeout(context.WithoutCancel(t.Context()), mcpTestTimeout)
	t.Cleanup(cancel)

	serverIn, clientOut := mcpTestPipe(t)
	clientIn, serverOut := mcpTestPipe(t)
	stopped := make(chan error, 1)

	go func() { stopped <- serveMCP(ctx, slog.DiscardHandler, serverIn, serverOut) }()

	notifications := make(chan *jsonrpc.Request, liveTestBuffer)
	//nolint:exhaustruct_v5 // Use SDK defaults for the test client.
	client := mcp.NewClient(&mcp.Implementation{Name: claudeCodeClient, Version: version}, &mcp.ClientOptions{
		Logger: slog.New(slog.DiscardHandler),
	})
	ioTransport := &mcp.IOTransport{Reader: clientIn, Writer: clientOut, MaxLineLength: 0}
	session, err := client.Connect(ctx, captureMCPTransport{transport: ioTransport, notifications: notifications}, nil)
	checkError(t, err)
	t.Cleanup(func() {
		checkError(t, session.Close())
		checkError(t, <-stopped)
	})

	return session, notifications
}

func callDeliveryStatus(t *testing.T, session *mcp.ClientSession) (deliveryStatusView, string) {
	t.Helper()

	res := callMCPTool(t, session, checkDeliveryTool, "")
	checkEqual(t, res.IsError, false)

	raw, err := json.Marshal(res.StructuredContent)
	checkError(t, err)

	return sessionJSON[deliveryStatusView](raw), string(raw)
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
	checkEqual(t, lost.Level == channelWarning && strings.HasPrefix(lost.Text, "Gateway connection lost at "), true)
	server.Close()

	view, _ = callDeliveryStatus(t, session)
	checkEqual(t, view.ConnectionState, "disconnected")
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
	checkEqual(t, strings.HasPrefix(lost.Text, "Gateway connection lost at "), true)

	reconnected := waitChannelNotice(ctx, t, notifications)
	checkEqual(t, reconnected.Level == "info" && strings.HasPrefix(reconnected.Text, "Gateway reconnected after "), true)

	view, _ := callDeliveryStatus(t, session)
	checkEqual(t, view.ConnectionState == "connected" && view.LastOutage != nil, true)
	checkRFC3339(t, view.LastOutage.Start)
	checkRFC3339(t, view.LastOutage.End)

	duration, err := time.ParseDuration(view.LastOutage.Duration)
	checkError(t, err)
	checkEqual(t, duration > 0 && strings.Contains(reconnected.Text, view.LastOutage.Duration), true)
	checkEqual(t, strings.Contains(reconnected.Text, view.LastOutage.Start), true)
}
