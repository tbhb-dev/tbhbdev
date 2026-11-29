// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"errors"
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

const (
	runEndedEvent = "run_ended"
	runEndedBody  = `{"run":"r1","status":"succeeded"}`
)

func tbhbHook(t *testing.T) (*tbhbWebhook, eventStore) {
	t.Helper()

	store := testStore(t, retention)

	hook := &tbhbWebhook{
		store:     store,
		telemetry: newTelemetry(slog.DiscardHandler, nil, nil),
		secret:    []byte(fixtureKey),
	}

	return hook, store
}

func tbhbSigned(ctx context.Context, event, delivery, body string) *http.Request {
	req := httptest.NewRequestWithContext(ctx, http.MethodPost, tbhbPath, strings.NewReader(body))
	req.Header.Set(tbhbEventHeader, event)
	req.Header.Set(tbhbDeliveryHeader, delivery)

	// The Grafana helper signs the body with the fixture key and hex-encodes the digest.
	req.Header.Set(tbhbSignatureHeader, "sha256="+grafanaSigned(ctx, body).Header.Get(grafanaSignature))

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

	expectStatus(t, hook.ServeHTTP, tbhbSigned(t.Context(), runEndedEvent, "d1", runEndedBody), http.StatusAccepted)

	msg, err := store.stream.GetMsg(t.Context(), 1)
	checkError(t, err)
	checkEqual(t, msg.Subject, "events.tbhb.run_ended")
	checkEqual(t, msg.Header.Get("Nats-Msg-Id"), "tbhb:d1")

	checkEqual(t, strings.Contains(string(msg.Data), `"delivery":"d1"`), true)
	checkEqual(t, strings.Contains(string(msg.Data), runEndedBody), true)
}

func TestTbhbSignature(t *testing.T) {
	t.Parallel()

	hook, store := tbhbHook(t)
	ctx := t.Context()

	missing := tbhbSigned(ctx, runEndedEvent, "d1", runEndedBody)
	missing.Header.Del(tbhbSignatureHeader)

	wrong := tbhbSigned(ctx, runEndedEvent, "d2", runEndedBody)
	wrong.Header.Set(tbhbSignatureHeader, "sha256="+zeroDigest)

	bare := tbhbSigned(ctx, runEndedEvent, "d3", runEndedBody)
	bare.Header.Set(tbhbSignatureHeader, zeroDigest)

	other := tbhbSigned(ctx, runEndedEvent, "d4", runEndedBody)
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

	expectStatus(t, hook.ServeHTTP, tbhbSigned(ctx, runEndedEvent, "d1", runEndedBody), http.StatusAccepted)
	expectStatus(t, hook.ServeHTTP, tbhbSigned(ctx, runEndedEvent, "d1", runEndedBody), http.StatusAccepted)
	checkEqual(t, storedCount(t, store), uint64(1))

	expectStatus(t, hook.ServeHTTP, tbhbSigned(ctx, runEndedEvent, "d1", `{"run":"r2"}`), http.StatusConflict)
	checkEqual(t, storedCount(t, store), uint64(1))
}

func TestTbhbRejectsBadRequests(t *testing.T) {
	t.Parallel()

	hook, store := tbhbHook(t)
	ctx := t.Context()

	for _, test := range []struct{ event, delivery, body string }{
		{"run.ended", "d1", runEndedBody},
		{"", "d2", runEndedBody},
		{"run ended", "d3", runEndedBody},
		{"*", "d4", runEndedBody},
		{runEndedEvent, "", runEndedBody},
		{runEndedEvent, "d5", `{"run":`},
		{runEndedEvent, "d6", ""},
	} {
		expectStatus(t, hook.ServeHTTP, tbhbSigned(ctx, test.event, test.delivery, test.body), http.StatusBadRequest)
	}

	get := httptest.NewRequestWithContext(ctx, http.MethodGet, tbhbPath, nil)
	expectStatus(t, hook.ServeHTTP, get, http.StatusMethodNotAllowed)

	huge := tbhbSigned(ctx, runEndedEvent, "d7", strings.Repeat("x", maxPayload+1))
	expectStatus(t, hook.ServeHTTP, huge, http.StatusRequestEntityTooLarge)

	broken := tbhbSigned(ctx, runEndedEvent, "d8", runEndedBody)
	broken.Body = io.NopCloser(failingBody{})
	expectStatus(t, hook.ServeHTTP, broken, http.StatusBadRequest)

	checkEqual(t, storedCount(t, store), uint64(0))
}

func TestTbhbPassesOtherPaths(t *testing.T) {
	t.Parallel()

	hook, store := tbhbHook(t)
	github := testWebhook(t, store, defaultBodyCap)
	handler := withTbhb(hook.secret, github, store, hook.telemetry)

	expectStatus(t, handler.ServeHTTP, signedRequest(t.Context(), "push", "g1", `{"message":"x"}`), http.StatusAccepted)
	checkEqual(t, withTbhb(nil, github, store, hook.telemetry), http.Handler(github))
}

func TestTbhbEventReadBack(t *testing.T) {
	t.Parallel()

	hook, store := tbhbHook(t)
	expectStatus(t, hook.ServeHTTP, tbhbSigned(t.Context(), runEndedEvent, "d1", runEndedBody), http.StatusAccepted)

	var tokens readTokens

	tokens.path = filepath.Join(t.TempDir(), "tokens")
	writeReadTokens(t, tokens.path, "reader", readFixture)
	checkError(t, tokens.load())

	api := readAPI{tokens: &tokens, store: store, telemetry: hook.telemetry}
	body := readRequest(t, api, eventsPath+"/1", "Bearer "+readFixture, http.StatusOK).Body.String()

	checkEqual(t, strings.Contains(body, `"provider":"tbhb"`), true)
	checkEqual(t, strings.Contains(body, `"event":"run_ended"`), true)
	checkEqual(t, strings.Contains(body, `"run":"r1"`), true)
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
	waitForGateway(ctx, t, &client, address, done)

	req := tbhbSigned(ctx, runEndedEvent, "serve-1", runEndedBody)
	req.RequestURI, req.URL.Scheme, req.URL.Host, req.Host = "", "http", address, address
	expectHTTPStatus(t, &client, req, http.StatusAccepted)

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

	for _, test := range []struct {
		want error
		file string
	}{
		{errTbhbSecret, blank},
		{os.ErrNotExist, blank + ".missing"},
	} {
		args := []string{serveCommand, "-github-secret=" + fixtureKey, "-tbhb-secret-file=" + test.file}
		err := run(t.Context(), io.Discard, slog.DiscardHandler, args)
		checkEqual(t, errors.Is(err, test.want), true)
	}
}
