// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"path/filepath"
	"sync"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const (
	gatewayStateNotConfigured = "not_configured"
	gatewayStateConnected     = "connected"
	gatewayStateDisconnected  = "disconnected"
)

type gatewayOutage struct {
	Start    string `json:"start"`
	End      string `json:"end"`
	Duration string `json:"duration"`
}

type mcpGateway struct {
	connectedSince time.Time
	lostAt         time.Time
	lastOutage     *gatewayOutage
	events         *slog.Logger
	reason         string
	logPath        string
	outcomes       gatewayOutcomes
	mu             sync.Mutex
	connected      bool
	notConfigured  bool
}

func (g *mcpGateway) setReason(reason string) {
	g.mu.Lock()
	defer g.mu.Unlock()

	g.reason = reason
}

func (g *mcpGateway) onReady() (time.Time, time.Time, bool) {
	g.mu.Lock()
	defer g.mu.Unlock()

	if g.connected {
		return time.Time{}, time.Time{}, false
	}

	now := time.Now().UTC()
	g.connected, g.connectedSince, g.reason = true, now, ""

	if g.lostAt.IsZero() {
		return time.Time{}, time.Time{}, false
	}

	lost := g.lostAt
	g.lostAt = time.Time{}
	g.lastOutage = &gatewayOutage{
		Start: lost.Format(time.RFC3339), End: now.Format(time.RFC3339),
		Duration: now.Sub(lost).Round(time.Millisecond).String(),
	}

	return lost, now, true
}

func (g *mcpGateway) onDisconnected() (time.Time, bool) {
	g.mu.Lock()
	defer g.mu.Unlock()

	if !g.connected {
		return time.Time{}, false
	}

	now := time.Now().UTC()
	g.connected, g.connectedSince, g.lostAt = false, time.Time{}, now

	return now, true
}

type checkDeliveryResult struct {
	LastOutage        *gatewayOutage  `json:"lastOutage,omitempty"`
	Cursor            *uint64         `json:"cursor,omitempty"`
	Status            string          `json:"status"`
	ClientVersion     string          `json:"clientVersion,omitempty"`
	Reason            string          `json:"reason,omitempty"`
	ConnectionState   string          `json:"connectionState"`
	ConnectedSince    string          `json:"connectedSince,omitempty"`
	DisconnectedSince string          `json:"disconnectedSince,omitempty"`
	StateFile         string          `json:"stateFile,omitempty"`
	LogFile           string          `json:"logFile,omitempty"`
	Outcomes          gatewayOutcomes `json:"outcomes"`
	Subscriptions     int             `json:"subscriptions"`
	Persistence       bool            `json:"persistence"`
}

func (g *mcpGateway) fillStatus(result *checkDeliveryResult) {
	g.mu.Lock()
	defer g.mu.Unlock()

	result.ConnectionState, result.Reason = gatewayStateDisconnected, g.reason
	result.Outcomes, result.LogFile = g.outcomes, g.logPath

	switch {
	case g.notConfigured:
		result.ConnectionState = gatewayStateNotConfigured
	case g.connected:
		result.ConnectionState, result.ConnectedSince = gatewayStateConnected, g.connectedSince.Format(time.RFC3339)
	case !g.lostAt.IsZero():
		result.DisconnectedSince = g.lostAt.Format(time.RFC3339)
	}

	if g.lastOutage != nil {
		outage := *g.lastOutage
		result.LastOutage = &outage
	}
}

func (t *notifyingTransport) checkDelivery(
	ctx context.Context, session *mcp.ServerSession, subs *mcpSubscriptions, gateway *mcpGateway,
) (*mcp.CallToolResult, any, error) {
	for _, event := range []string{"self_test", echoKind} {
		err := t.deliverChannel(ctx, session, channelEvent{
			provider: mcpServerName, event: event, delivery: "", repository: nil,
			payload: json.RawMessage(`{"message":"Local stdio delivery test"}`),
		})
		if err != nil {
			return nil, nil, err
		}
	}

	clientVersion := session.InitializeParams().ClientInfo.Version

	list, cursor := subs.snapshot()
	result := checkDeliveryResult{
		LastOutage: nil, Cursor: cursor, Status: "Sent self_test and echo over stdio.",
		ClientVersion: clientVersion, Reason: "",
		ConnectionState: gatewayStateNotConfigured, ConnectedSince: "", DisconnectedSince: "",
		StateFile: "", LogFile: "", Outcomes: gatewayOutcomes{Delivered: 0, Duplicate: 0, Failed: 0},
		Subscriptions: len(list), Persistence: subs.state.file != "",
	}

	if result.Persistence {
		result.StateFile = filepath.Join(subs.state.dir, subs.state.file)
	}

	if gateway != nil {
		gateway.fillStatus(&result)
	}

	return nil, result, nil
}

func gatewayConnectionLost(at time.Time) channelNotice {
	return channelNotice{
		Level: channelWarning, Text: "Gateway connection lost at " + at.UTC().Format(time.RFC3339) + ".",
	}
}

func gatewayRestored(count int) channelNotice {
	return channelNotice{
		Level: "info", Text: fmt.Sprintf("Restored %d subscriptions after a restart.", count),
	}
}

func gatewayReconnected(lostAt, at time.Time) channelNotice {
	return channelNotice{
		Level: "info",
		Text: fmt.Sprintf("Gateway reconnected after %s (lost at %s).",
			at.Sub(lostAt).Round(time.Millisecond), lostAt.UTC().Format(time.RFC3339)),
	}
}
