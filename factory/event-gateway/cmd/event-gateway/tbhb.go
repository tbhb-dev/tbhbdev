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

// loadTbhbSecret leaves the route disabled when the flag is absent. An empty or
// unreadable secret fails startup when the flag is set.
func (cfg *serveConfig) loadTbhbSecret() ([]byte, error) {
	if cfg.tbhbFile == nil {
		return []byte{}, nil
	}

	secret, err := readSecret(nil, cfg.tbhbFile, "")
	if err != nil {
		return nil, err
	}

	if len(bytes.TrimSpace(secret)) == 0 {
		return nil, errTbhbSecret
	}

	return secret, nil
}

type tbhbWebhook struct {
	store     eventStore
	telemetry telemetry
	secret    []byte
}

// withTbhb puts the tbhb route in front of the other handlers when enabled.
func withTbhb(secret []byte, next http.Handler, store eventStore, signals telemetry) http.Handler {
	if len(secret) == 0 {
		return next
	}

	hook := tbhbWebhook{store: store, telemetry: signals, secret: secret}

	return http.HandlerFunc(func(response http.ResponseWriter, request *http.Request) {
		if request.URL.EscapedPath() == tbhbPath {
			hook.ServeHTTP(response, request)

			return
		}

		next.ServeHTTP(response, request)
	})
}

func (h *tbhbWebhook) ServeHTTP(response http.ResponseWriter, request *http.Request) {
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
		Type:       eventEnvelopeType,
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
