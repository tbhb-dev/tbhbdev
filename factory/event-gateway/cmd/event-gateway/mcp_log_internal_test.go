// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"log/slog"
	"os"
	"path/filepath"
	"runtime"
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

	chunk := bytes.Repeat([]byte("x"), gatewayLogLimit/2+1)
	for range 5 {
		_, err = log.Write(chunk)
		checkError(t, err)
	}

	checkError(t, log.Close())

	for _, name := range []string{path, path + gatewayLogBackup} {
		info, statErr := os.Stat(name)
		checkError(t, statErr)
		checkEqual(t, info.Size() <= gatewayLogLimit, true)
	}

	_, err = os.Stat(path + ".2")
	checkEqual(t, os.IsNotExist(err), true)

	reopened, err := openRotatingLog(path)
	checkError(t, err)
	info, err := os.Stat(path)
	checkError(t, err)
	checkEqual(t, info.Size() > 0, true)
	checkError(t, reopened.Close())
	checkEqual(t, reopened.Close() != nil, true)

	_, err = reopened.Write([]byte("x"))
	checkEqual(t, err != nil, true)
}

func TestMCPGatewayLogSharedRotation(t *testing.T) {
	t.Parallel()

	if runtime.GOOS == "windows" {
		t.Skip("rotation requires renaming a file while another descriptor is open")
	}

	dir := t.TempDir()
	path := filepath.Join(dir, gatewayLogName)

	var writers [2]*rotatingLog

	for index := range writers {
		log, err := openRotatingLog(path)
		checkError(t, err)
		t.Cleanup(func() { checkError(t, log.Close()) })

		writers[index] = log
	}

	// Different chunk sizes stagger when writers would rotate with private size counters.
	const quarter = gatewayLogLimit / 4

	sizes := [2]int{quarter + 1, quarter}

	var lastChunks [2][]byte

	for index, marker := range []byte("abcdefghijklmnopqrstuvwxy") {
		writer := index % len(writers)
		chunk := bytes.Repeat([]byte{marker}, sizes[writer])
		_, err := writers[writer].Write(chunk)
		checkError(t, err)

		lastChunks[writer] = chunk
	}

	root, err := os.OpenRoot(dir)
	checkError(t, err)
	t.Cleanup(func() { checkError(t, root.Close()) })

	main, err := root.ReadFile(gatewayLogName)
	checkError(t, err)
	checkEqual(t, len(main) <= gatewayLogLimit, true)

	backup, err := root.ReadFile(gatewayLogName + gatewayLogBackup)
	checkError(t, err)
	checkEqual(t, len(backup) <= gatewayLogLimit, true)

	_, err = root.Stat(gatewayLogName + ".2")
	checkEqual(t, os.IsNotExist(err), true)

	for writer, chunk := range lastChunks {
		if !bytes.Contains(main, chunk) && !bytes.Contains(backup, chunk) {
			t.Errorf("last chunk from writer %d is missing from both log files", writer)
		}
	}
}

func TestMCPGatewayLogReopensAfterExternalRename(t *testing.T) {
	t.Parallel()

	if runtime.GOOS == "windows" {
		t.Skip("the external rename requires moving an open file")
	}

	dir := t.TempDir()
	path := filepath.Join(dir, gatewayLogName)
	log, err := openRotatingLog(path)
	checkError(t, err)
	t.Cleanup(func() { checkError(t, log.Close()) })

	_, err = log.Write([]byte("before\n"))
	checkError(t, err)

	root, err := os.OpenRoot(dir)
	checkError(t, err)
	t.Cleanup(func() { checkError(t, root.Close()) })

	moved := gatewayLogName + ".moved"
	checkError(t, root.Rename(gatewayLogName, moved))

	_, err = log.Write([]byte("after\n"))
	checkError(t, err)

	current, err := root.ReadFile(gatewayLogName)
	checkError(t, err)
	checkEqual(t, string(current), "after\n")

	previous, err := root.ReadFile(moved)
	checkError(t, err)
	checkEqual(t, string(previous), "before\n")
}

func TestMCPGatewayLogFailures(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	closeLog := new(mcpGateway).openLog(dir)
	closeLog()

	path := filepath.Join(dir, gatewayLogName)
	checkError(t, os.Mkdir(path+gatewayLogLock, gatewayLogDirMode))
	_, err := openRotatingLog(path)
	checkEqual(t, err != nil, true)

	blocked := filepath.Join(dir, "blocked")
	log, err := openRotatingLog(filepath.Join(blocked, gatewayLogName))
	checkError(t, err)
	t.Cleanup(func() { _ = log.Close() })
	checkError(t, os.RemoveAll(blocked))
	checkError(t, os.WriteFile(blocked, nil, gatewayLogFileMode))

	_, err = log.Write(bytes.Repeat([]byte("x"), gatewayLogLimit+1))
	checkEqual(t, err != nil, true)

	_, err = openRotatingLog(filepath.Join(blocked, "sub", gatewayLogName))
	checkEqual(t, err != nil, true)
}

func TestMCPGatewayLogWriteFailures(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()
	path := filepath.Join(dir, gatewayLogName)
	log, err := openRotatingLog(path)
	checkError(t, err)
	t.Cleanup(func() { checkError(t, log.Close()) })

	backup := path + gatewayLogBackup
	checkError(t, os.Mkdir(backup, gatewayLogDirMode))
	_, err = log.Write(bytes.Repeat([]byte("x"), gatewayLogLimit+1))
	checkEqual(t, err != nil, true)

	checkError(t, os.Remove(backup))
	_, err = log.Write([]byte("retry\n"))
	checkError(t, err)

	readOnly, err := os.Open(path)
	checkError(t, err)
	checkError(t, log.file.Close())
	log.file = readOnly

	_, err = log.Write([]byte("unwritable\n"))
	checkEqual(t, err != nil, true)
}

func TestMCPGatewayLogLockFailure(t *testing.T) {
	t.Parallel()

	if runtime.GOOS != "linux" {
		t.Skip("exercise flock failure on Linux")
	}

	log, err := openRotatingLog(filepath.Join(t.TempDir(), gatewayLogName))
	checkError(t, err)
	t.Cleanup(func() { _ = log.Close() })
	checkError(t, log.lockFile.Close())

	_, err = log.Write([]byte("unlocked\n"))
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
	_, peer, notifier := connectMCPClient(t, claudeCodeClient, notifications)
	_, initialized, stop := startMCPGateway(ctx, subs, notifier, logger)

	defer stop()

	initialized(ctx, &mcp.InitializedRequest{Session: peer, Params: nil, Extra: nil})

	notice := readChannelNotification(t, <-notifications)
	checkEqual(t, notice.Content, `{"level":"info","text":"Restored 3 subscriptions after a restart."}`)
}
