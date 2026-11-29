// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"io"
	"log/slog"
	"net"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

const runEnded = `{"run":"r1","status":"succeeded"}`

func tbhbHook(t *testing.T) (*tbhbWebhook, eventStore) {
	t.Helper()

	store := testStore(t, retention)
	hook, err := newTbhbWebhook([]byte(fixtureKey))
	checkError(t, err)

	hook.store, hook.telemetry = store, newTelemetry(slog.DiscardHandler, nil, nil)

	return hook, store
}

func tbhbSigned(ctx context.Context, event, delivery, body string) *http.Request {
	req := httptest.NewRequestWithContext(ctx, http.MethodPost, tbhbPath, strings.NewReader(body))
	req.Header.Set(tbhbEventHeader, event)
	req.Header.Set(tbhbDeliveryHeader, delivery)

	mac := hmac.New(sha256.New, []byte(fixtureKey))
	//nolint:errcheck // The hash.Hash contract guarantees that Write succeeds.
	_, _ = io.WriteString(mac, body)
	req.Header.Set(tbhbSignatureHeader, "sha256="+hex.EncodeToString(mac.Sum(nil)))

	return req
}

func storedCount(t *testing.T, store eventStore) uint64 {
	t.Helper()

	info, err := store.stream.Info(t.Context())
	checkError(t, err)

	return info.State.Msgs
}

func TestTbhbStoresEvent(t *testing.T) {
	t.Parallel()

	hook, store := tbhbHook(t)

	expectStatus(t, hook.ServeHTTP, tbhbSigned(t.Context(), "run_ended", "d1", runEnded), http.StatusAccepted)

	msg, err := store.stream.GetMsg(t.Context(), 1)
	checkError(t, err)
	checkEqual(t, msg.Subject, "events.tbhb.run_ended")
	checkEqual(t, msg.Header.Get("Nats-Msg-Id"), "tbhb:d1")

	var stored envelope

	checkError(t, json.Unmarshal(bytes.SplitN(msg.Data, []byte("\n"), 2)[0], &stored))
	checkEqual(t, stored.Provider, tbhbProvider)
	checkEqual(t, stored.Delivery, "d1")
	checkEqual(t, strings.Contains(string(msg.Data), runEnded), true)
}

func TestTbhbSignature(t *testing.T) {
	t.Parallel()

	hook, store := tbhbHook(t)
	ctx := t.Context()

	missing := tbhbSigned(ctx, "run_ended", "d1", runEnded)
	missing.Header.Del(tbhbSignatureHeader)

	wrong := tbhbSigned(ctx, "run_ended", "d2", runEnded)
	wrong.Header.Set(tbhbSignatureHeader, "sha256="+zeroDigest)

	bare := tbhbSigned(ctx, "run_ended", "d3", runEnded)
	bare.Header.Set(tbhbSignatureHeader, zeroDigest)

	other := tbhbSigned(ctx, "run_ended", "d4", runEnded)
	other.Body = io.NopCloser(strings.NewReader(`{"run":"r2"}`))

	for _, req := range []*http.Request{missing, wrong, bare, other} {
		expectStatus(t, hook.ServeHTTP, req, http.StatusUnauthorized)
	}

	checkEqual(t, storedCount(t, store), uint64(0))
}

func TestTbhbDuplicates(t *testing.T) {
	t.Parallel()

	hook, store := tbhbHook(t)
	ctx := t.Context()

	expectStatus(t, hook.ServeHTTP, tbhbSigned(ctx, "run_ended", "d1", runEnded), http.StatusAccepted)
	expectStatus(t, hook.ServeHTTP, tbhbSigned(ctx, "run_ended", "d1", runEnded), http.StatusAccepted)
	checkEqual(t, storedCount(t, store), uint64(1))

	expectStatus(t, hook.ServeHTTP, tbhbSigned(ctx, "run_ended", "d1", `{"run":"r2"}`), http.StatusConflict)
	checkEqual(t, storedCount(t, store), uint64(1))
}

func TestTbhbRejectsBadRequests(t *testing.T) {
	t.Parallel()

	hook, store := tbhbHook(t)
	ctx := t.Context()

	for _, test := range []struct{ event, delivery, body string }{
		{"run.ended", "d1", runEnded},
		{"", "d2", runEnded},
		{"run ended", "d3", runEnded},
		{"*", "d4", runEnded},
		{"run_ended", "", runEnded},
		{"run_ended", "d5", "not json"},
		{"run_ended", "d6", ""},
	} {
		expectStatus(t, hook.ServeHTTP, tbhbSigned(ctx, test.event, test.delivery, test.body), http.StatusBadRequest)
	}

	checkEqual(t, storedCount(t, store), uint64(0))

	get := httptest.NewRequestWithContext(ctx, http.MethodGet, tbhbPath, nil)
	expectStatus(t, hook.ServeHTTP, get, http.StatusMethodNotAllowed)

	huge := tbhbSigned(ctx, "run_ended", "d7", strings.Repeat("x", maxPayload+1))
	expectStatus(t, hook.ServeHTTP, huge, http.StatusRequestEntityTooLarge)
}

func TestTbhbPassesOtherPaths(t *testing.T) {
	t.Parallel()

	hook, store := tbhbHook(t)
	github := testWebhook(t, store, defaultBodyCap)
	handler := withTbhb(hook, github, store, hook.telemetry)

	expectStatus(t, handler.ServeHTTP, signedRequest(t.Context(), "push", "g1", `{"message":"x"}`), http.StatusAccepted)
	checkEqual(t, withTbhb(nil, github, store, hook.telemetry), http.Handler(github))
}

func TestTbhbWebhookRequiresSecret(t *testing.T) {
	t.Parallel()

	for _, secret := range [][]byte{nil, {}, []byte(" \t\n")} {
		_, err := newTbhbWebhook(secret)
		checkEqual(t, err == errTbhbSecret, true)
	}
}

func TestTbhbEventReadBack(t *testing.T) {
	t.Parallel()

	hook, store := tbhbHook(t)
	expectStatus(t, hook.ServeHTTP, tbhbSigned(t.Context(), "run_ended", "d1", runEnded), http.StatusAccepted)

	var tokens readTokens

	tokens.path = filepath.Join(t.TempDir(), "tokens")
	writeReadTokens(t, tokens.path, "reader", readFixture)
	checkError(t, tokens.load())

	api := readAPI{tokens: &tokens, store: store, telemetry: hook.telemetry}
	body := readRequest(t, api, eventsPath+"/1", "Bearer "+readFixture, http.StatusOK).Body.String()

	checkEqual(t, strings.Contains(body, `"provider":"tbhb"`), true)
	checkEqual(t, strings.Contains(body, `"event":"run_ended"`), true)
	checkEqual(t, strings.Contains(body, `"run":"r1"`), true)

	list := readRequest(t, api, eventsPath+"?provider=tbhb", "Bearer "+readFixture, http.StatusOK).Body.String()
	checkEqual(t, strings.Contains(list, `"delivery":"d1"`), true)
}

func TestTbhbServeFlag(t *testing.T) {
	t.Parallel()

	ctx, cancel := context.WithTimeout(t.Context(), 10*time.Second)
	defer cancel()

	var listenConfig net.ListenConfig

	listener, err := listenConfig.Listen(ctx, "tcp", "127.0.0.1:0")
	checkError(t, err)

	address := listener.Addr().String()
	checkError(t, listener.Close())

	dir := t.TempDir()
	secret := filepath.Join(dir, "secret")
	checkError(t, os.WriteFile(secret, []byte(fixtureKey+"\n"), 0o600))

	var logs bytes.Buffer

	done := make(chan error, 1)
	go func() {
		args := []string{
			serveCommand, "-listen=" + address, storeDirFlag + dir, "-github-secret-file=" + secret,
			"-tbhb-secret-file=" + secret,
		}
		done <- run(ctx, io.Discard, slog.NewJSONHandler(&logs, nil), args)
	}()

	var client http.Client

	t.Cleanup(client.CloseIdleConnections)

	req := tbhbSigned(ctx, "run_ended", "serve-1", runEnded)
	req.RequestURI, req.URL.Scheme, req.URL.Host, req.Host = "", "http", address, address

	for {
		response, requestErr := client.Do(req.Clone(ctx))
		if requestErr == nil {
			checkError(t, response.Body.Close())
			checkEqual(t, response.StatusCode, http.StatusAccepted)

			break
		}

		select {
		case serveErr := <-done:
			t.Fatalf("gateway stopped before accepting the event: %v", serveErr)
		case <-ctx.Done():
			t.Fatal(ctx.Err())
		case <-time.After(10 * time.Millisecond):
		}
	}

	cancel()
	checkError(t, <-done)
	checkEqual(t, strings.Contains(logs.String(), `"providers":["github","tbhb"]`), true)
}

func TestTbhbSecretFile(t *testing.T) {
	t.Parallel()

	var cfg serveConfig

	checkError(t, cfg.parse(io.Discard, nil))
	checkEqual(t, cfg.tbhbFile == nil, true)

	blank := filepath.Join(t.TempDir(), "blank")
	checkError(t, os.WriteFile(blank, []byte(" \n"), 0o600))

	_, err := loadTbhbWebhook(blank)
	checkEqual(t, err == errTbhbSecret, true)

	_, err = loadTbhbWebhook(blank + ".missing")
	checkEqual(t, err != nil, true)
}
