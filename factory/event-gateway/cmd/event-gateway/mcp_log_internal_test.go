// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"log/slog"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/jsonrpc"
	"github.com/modelcontextprotocol/go-sdk/mcp"

	"github.com/tbhb-dev/tbhbdev/factory/event-gateway/internal/filter"
)

func TestMCPGatewayEventLog(t *testing.T) {
	t.Parallel()

	path := filepath.Join(t.TempDir(), "logs", gatewayLogName)
	gateway := new(mcpGateway)
	closeLog := gateway.openLog(path)

	var deliveries gatewayDeliveries

	deliveries.ids = make(map[string]struct{})
	delivered := true
	notify := func(channelEvent) bool { return delivered }
	forward := func(delivery string) {
		frame := `{"type":"event","provider":"github","delivery":"` + delivery +
			`","payload":{"secret":"payload-text"}}`
		event := sessionJSON[sessionObject]([]byte(frame))
		forwardGatewayFrame(event, new(mcpSubscriptions), &deliveries, gateway, notify)
	}

	forward("d1")
	forward("d1")

	delivered = false

	forward("d2")
	closeLog()

	checkEqual(t, gateway.outcomes, gatewayOutcomes{Delivered: 1, Duplicate: 1, Failed: 1})

	root, err := os.OpenRoot(filepath.Dir(path))
	checkError(t, err)

	data, err := root.ReadFile(gatewayLogName)
	checkError(t, err)

	lines := strings.Split(strings.TrimSpace(string(data)), "\n")
	checkEqual(t, len(lines), 3)

	wants := []string{"outcome=delivered delivery=d1", "outcome=duplicate delivery=d1", "outcome=failed delivery=d2"}
	for index, want := range wants {
		checkEqual(t, strings.Contains(lines[index], want), true)
		checkEqual(t, strings.Contains(lines[index], "payload-text"), false)
	}
}

func TestMCPGatewayLogRotation(t *testing.T) {
	t.Parallel()

	path := filepath.Join(t.TempDir(), gatewayLogName)
	log, err := openRotatingLog(path)
	checkError(t, err)
	peer, err := openRotatingLog(path)
	checkError(t, err)

	clients := []*rotatingLog{log, peer}
	chunk := bytes.Repeat([]byte("x"), gatewayLogLimit/2)

	for index := range 8 {
		chunk[0] = byte('a' + index)
		_, err = clients[index%len(clients)].Write(chunk)
		checkError(t, err)

		info, statErr := os.Stat(path)
		checkError(t, statErr)
		checkEqual(t, info.Size() <= gatewayLogLimit, true)
	}

	checkError(t, log.Close())
	checkError(t, peer.Close())

	var contents []byte

	for _, name := range []string{path, path + gatewayLogBackup} {
		data, readErr := os.ReadFile(filepath.Clean(name))
		checkError(t, readErr)
		checkEqual(t, len(data) <= gatewayLogLimit, true)

		contents = append(contents, data...)
	}

	checkEqual(t, bytes.ContainsRune(contents, 'g'), true)
	checkEqual(t, bytes.ContainsRune(contents, 'h'), true)

	_, err = os.Stat(path + ".2")
	checkEqual(t, os.IsNotExist(err), true)

	reopened, err := openRotatingLog(path)
	checkError(t, err)
	checkEqual(t, reopened.size > 0, true)
	checkError(t, reopened.Close())
	checkEqual(t, reopened.Close() != nil, true)

	_, err = reopened.Write([]byte("x"))
	checkEqual(t, err != nil, true)

	checkError(t, os.Remove(path))

	_, err = reopened.Write([]byte("x"))
	checkEqual(t, err != nil, true)
}

func TestMCPGatewayLogRotationStalePeer(t *testing.T) {
	t.Parallel()

	path := filepath.Join(t.TempDir(), gatewayLogName)
	log, err := openRotatingLog(path)
	checkError(t, err)

	full := bytes.Repeat([]byte("x"), gatewayLogLimit)
	_, err = log.Write(full)
	checkError(t, err)

	peer, err := openRotatingLog(path)
	checkError(t, err)
	_, err = log.Write([]byte("rotated\n"))
	checkError(t, err)
	checkError(t, log.Close())

	_, err = peer.Write([]byte("peer\n"))
	checkError(t, err)

	current, err := os.ReadFile(filepath.Clean(path))
	checkError(t, err)
	checkEqual(t, string(current), "rotated\npeer\n")

	backup, err := os.ReadFile(filepath.Clean(path + gatewayLogBackup))
	checkError(t, err)
	checkEqual(t, bytes.Equal(backup, full), true)

	checkError(t, os.Remove(path))

	_, err = peer.Write([]byte("recreated\n"))
	checkError(t, err)
	checkError(t, peer.Close())

	current, err = os.ReadFile(filepath.Clean(path))
	checkError(t, err)
	checkEqual(t, string(current), "recreated\n")
}

func TestMCPGatewayLogFailures(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	closeLog := new(mcpGateway).openLog(dir)
	closeLog()

	path := filepath.Join(dir, gatewayLogName)
	log, err := openRotatingLog(path)
	checkError(t, err)
	checkError(t, os.Mkdir(path+gatewayLogBackup, gatewayLogDirMode))

	_, err = log.Write(bytes.Repeat([]byte("x"), gatewayLogLimit+1))
	checkEqual(t, err != nil, true)
	checkEqual(t, strings.HasPrefix(err.Error(), "rotate gateway log:"), true)

	log.file, err = os.Open(filepath.Clean(path))
	checkError(t, err)
	_, err = log.Write([]byte("x"))
	checkEqual(t, err != nil, true)
	checkError(t, log.Close())

	blocked := filepath.Join(dir, "blocked")
	log, err = openRotatingLog(filepath.Join(blocked, gatewayLogName))
	checkError(t, err)
	checkError(t, os.RemoveAll(blocked))
	checkError(t, os.WriteFile(blocked, nil, gatewayLogFileMode))

	_, err = log.Write([]byte("x"))
	checkEqual(t, err != nil, true)
	checkEqual(t, strings.HasPrefix(err.Error(), "reopen gateway log:"), true)

	_, err = openRotatingLog(filepath.Join(blocked, "sub", gatewayLogName))
	checkEqual(t, err != nil, true)
}

func TestMCPGatewayWithoutStateDir(t *testing.T) {
	t.Setenv(mcpStateHomeEnv, "")
	t.Setenv("HOME", "")
	t.Setenv(gatewayURLEnv, "")
	t.Setenv(gatewayTokenEnv, "")
	checkEqual(t, gatewayLogPath(), "")

	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()

	_, _, notifier := connectMCPClient(t, claudeCodeClient, make(chan *jsonrpc.Request, 1))
	_, _, stop := startMCPGateway(ctx, new(mcpSubscriptions), notifier, slog.New(slog.DiscardHandler))
	stop()
}

func TestMCPCheckDeliveryOutcomesAndLogPath(t *testing.T) {
	stateDir := t.TempDir()
	setMCPStateKeys(t, [3]string{})
	t.Setenv(mcpStateHomeEnv, stateDir)
	t.Setenv(gatewayURLEnv, "")
	t.Setenv(gatewayTokenEnv, "")

	session, _ := startServedMCPClient(t)
	view, _ := callDeliveryStatus(t, session)
	checkEqual(t, view.LogFile, filepath.Join(stateDir, mcpServerName, gatewayLogName))
	checkEqual(t, view.Outcomes, gatewayOutcomes{Delivered: 0, Duplicate: 0, Failed: 0})

	gateway := new(mcpGateway)
	gateway.record(gatewayDelivered, "d1")
	gateway.record(gatewayDuplicate, "d1")

	var result checkDeliveryResult

	gateway.fillStatus(&result)
	checkEqual(t, result.Outcomes, gatewayOutcomes{Delivered: 1, Duplicate: 1, Failed: 0})
}

func TestMCPGatewayRestoredNotice(t *testing.T) {
	ctx, cancel := context.WithTimeout(t.Context(), 5*time.Second)
	defer cancel()

	const restored = 3

	stateDir := t.TempDir()
	setMCPStateKeys(t, [3]string{mcpStateTestKey, "", ""})
	t.Setenv(mcpStateHomeEnv, stateDir)
	t.Setenv(gatewayURLEnv, "")
	t.Setenv(gatewayTokenEnv, "")

	logger := slog.New(slog.DiscardHandler)
	subs := loadMCPSubscriptions(ctx, logger)
	checkEqual(t, subs.restored, 0)

	for index := range restored {
		repo := "owner/repo" + strconv.Itoa(index)
		sub, err := filter.Parse([]byte(strings.Replace(mcpStateTestSubscription, "owner/repo", repo, 1)))
		checkError(t, err)
		checkEqual(t, subs.set(sub, true), true)
	}

	subs = loadMCPSubscriptions(ctx, logger)
	checkEqual(t, subs.restored, restored)

	notifications := make(chan *jsonrpc.Request, restored)
	logs := make(chan *jsonrpc.Request, restored)
	_, peer, notifier := connectMCPCapturing(t, new(mcpSubscriptions), claudeCodeClient,
		captureMCPTransport{transport: nil, notifications: notifications, logs: logs})
	_, initialized, stop := startMCPGateway(ctx, subs, notifier, logger)

	defer stop()

	initialized(ctx, &mcp.InitializedRequest{Session: peer, Params: nil, Extra: nil, ID: jsonrpc.ID{}})

	notice := readChannelNotification(t, <-notifications)
	checkEqual(t, notice.Content, `{"level":"info","text":"Restored 3 subscriptions after a restart."}`)

	logged := sessionJSON[logParameters]((<-logs).Params)
	checkEqual(t, logged.Data, "Restored 3 subscriptions after a restart.")
}
