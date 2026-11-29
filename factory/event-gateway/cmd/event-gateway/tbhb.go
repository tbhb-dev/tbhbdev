// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"time"
)

const (
	tbhbProvider        = "tbhb"
	tbhbPath            = "/webhooks/tbhb"
	tbhbEventHeader     = "X-Tbhb-Event"
	tbhbDeliveryHeader  = "X-Tbhb-Delivery"
	tbhbSignatureHeader = "X-Tbhb-Signature-256"
)

var errTbhbSecret = errors.New("the tbhb webhook secret is required and must contain a non-whitespace character")

// tbhbHandler returns nil unless the secret file flag is set. An empty or
// unreadable secret then fails startup.
func (cfg *serveConfig) tbhbHandler() (*tbhbWebhook, error) {
	if cfg.tbhbFile == nil {
		return nil, nil //nolint:nilnil // A nil handler means the route is disabled.
	}

	secret, err := readSecret(nil, cfg.tbhbFile, "")
	if err != nil {
		return nil, err
	}

	return newTbhbWebhook(secret)
}

// tbhbWebhook takes tbhb's own events on the tbhb route and passes every other
// path on.
type tbhbWebhook struct {
	next      http.Handler
	store     eventStore
	telemetry telemetry
	secret    []byte
}

func newTbhbWebhook(secret []byte) (*tbhbWebhook, error) {
	if len(bytes.TrimSpace(secret)) == 0 {
		return nil, errTbhbSecret
	}

	//nolint:exhaustruct_v5 // Serve opens and attaches the store, telemetry and next handler after validating the secret.
	return &tbhbWebhook{secret: secret}, nil
}

// withTbhb puts the tbhb route in front of the other handlers when enabled.
func withTbhb(tbhb *tbhbWebhook, next http.Handler, store eventStore, signals telemetry) http.Handler {
	if tbhb == nil {
		return next
	}

	tbhb.store, tbhb.telemetry, tbhb.next = store, signals, next

	return tbhb
}

func (h *tbhbWebhook) ServeHTTP(response http.ResponseWriter, request *http.Request) {
	if request.URL.EscapedPath() != tbhbPath {
		h.next.ServeHTTP(response, request)

		return
	}

	if request.Method != http.MethodPost {
		response.WriteHeader(http.StatusMethodNotAllowed)

		return
	}

	ctx, span := h.telemetry.tracer.Start(request.Context(), "tbhb webhook")
	defer span.End()

	event := request.Header.Get(tbhbEventHeader)
	status := h.ingest(response, request.WithContext(ctx), event)
	h.telemetry.record(ctx, span, event, status)
	response.WriteHeader(status)
}

func (h *tbhbWebhook) ingest(response http.ResponseWriter, request *http.Request, event string) int {
	receivedAt := time.Now().UTC()
	delivery := request.Header.Get(tbhbDeliveryHeader)

	digest, err := decodeSignature(request.Header.Get(tbhbSignatureHeader))
	if err != nil {
		return http.StatusUnauthorized
	}

	body, err := io.ReadAll(http.MaxBytesReader(response, request.Body, maxPayload))
	if _, tooLarge := errors.AsType[*http.MaxBytesError](err); tooLarge {
		return http.StatusRequestEntityTooLarge
	}

	if err != nil {
		return http.StatusBadRequest
	}

	if !verifySignature(h.secret, body, digest) {
		return http.StatusUnauthorized
	}

	if delivery == "" || !json.Valid(body) {
		return http.StatusBadRequest
	}

	message := envelope{
		Type:       "event",
		Provider:   tbhbProvider,
		Event:      event,
		Delivery:   delivery,
		Repository: nil,
		ReceivedAt: receivedAt.Format(time.RFC3339Nano),
		Payload:    body,
		projected:  nil,
	}

	return publishStatus(h.store.publish(request.Context(), message))
}
