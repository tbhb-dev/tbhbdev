// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package httpin serves authenticated webhooks on listener-specific handlers.
package httpin

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"io"
	"net/http"
	"slices"
	"strings"
	"time"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
	"go.tbhb.dev/tbhbdev/factory/events/internal/domain/intake"
)

var _ error = (*http.MaxBytesError)(nil)

type githubWebhook struct {
	store   intake.Store
	secrets [][]byte
}

// Public returns the GitHub handler for the public listener. It accepts a
// request signed with the organization hook's secret or the App hook's secret.
// The two secrets must be set and distinct, or the route stays off.
func Public(store intake.Store, organization, app []byte) http.Handler {
	if len(bytes.TrimSpace(organization)) == 0 || len(bytes.TrimSpace(app)) == 0 || bytes.Equal(organization, app) {
		return http.NotFoundHandler()
	}

	return githubWebhook{store: store, secrets: [][]byte{bytes.Clone(organization), bytes.Clone(app)}}
}

func (h githubWebhook) ServeHTTP(response http.ResponseWriter, request *http.Request) {
	if request.URL.EscapedPath() != "/webhooks/github" || request.Method != http.MethodPost {
		http.NotFound(response, request)

		return
	}

	status := h.ingest(response, request)
	if status == http.StatusRequestEntityTooLarge {
		http.Error(response, "GitHub webhook body exceeds the store limit", status)

		return
	}

	response.WriteHeader(status)
}

func (h githubWebhook) verified(body, digest []byte) bool {
	return slices.ContainsFunc(h.secrets, func(secret []byte) bool { return intake.CheckMAC(secret, body, digest) })
}

func (h githubWebhook) ingest(response http.ResponseWriter, request *http.Request) int {
	receivedAt := time.Now().UTC()

	if request.ContentLength > envelope.MaxBody {
		return http.StatusRequestEntityTooLarge
	}

	body, err := io.ReadAll(http.MaxBytesReader(response, request.Body, envelope.MaxBody))
	if _, tooLarge := errors.AsType[*http.MaxBytesError](err); tooLarge {
		return http.StatusRequestEntityTooLarge
	}

	signature, ok := strings.CutPrefix(request.Header.Get("X-Hub-Signature-256"), "sha256=")
	if !ok || len(signature) != hex.EncodedLen(sha256.Size) {
		return http.StatusUnauthorized
	}

	digest, decodeErr := hex.DecodeString(signature)
	if decodeErr != nil {
		return http.StatusUnauthorized
	}

	if err != nil {
		return http.StatusBadRequest
	}

	if !h.verified(body, digest) {
		return http.StatusUnauthorized
	}

	err = intake.GitHub(
		request.Context(),
		h.store,
		request.Header.Get("X-Github-Event"),
		request.Header.Get("X-Github-Delivery"),
		body,
		receivedAt,
	)

	switch {
	case err == nil:
		return http.StatusAccepted
	case errors.Is(err, intake.ErrPayload):
		return http.StatusBadRequest
	case errors.Is(err, intake.ErrBodyConflict):
		return http.StatusConflict
	case errors.Is(err, intake.ErrStoreLimit):
		return http.StatusRequestEntityTooLarge
	default:
		return http.StatusServiceUnavailable
	}
}
