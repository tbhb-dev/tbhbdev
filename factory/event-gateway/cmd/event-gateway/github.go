// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"regexp"
	"strings"
	"time"

	"github.com/nats-io/nats.go"
)

var _ error = (*http.MaxBytesError)(nil)

const (
	defaultBodyCap = 5 << 20
	githubProvider = "github"
)

const eventEnvelopeType = "event"

const (
	webhookPath    = "/webhooks/github"
	healthPath     = "/healthz"
	eventHeader    = "X-Github-Event"
	deliveryHeader = "X-Github-Delivery"
)

var (
	githubEvent    = regexp.MustCompile(`^[a-z][a-z0-9_]{0,63}$`)
	githubDelivery = regexp.MustCompile(`^[A-Za-z0-9_-]{1,128}$`)
)

//nolint:tagliatelle // The envelope uses the gateway protocol field names.
type envelope struct {
	Type       string  `json:"type"`
	Provider   string  `json:"provider"`
	Event      string  `json:"event"`
	Delivery   string  `json:"delivery"`
	Repository *string `json:"repository"`
	ReceivedAt string  `json:"received_at"`
	Payload    []byte  `json:"-"`
	projected  []byte
}

func (event envelope) encode() []byte {
	//nolint:errcheck,errchkjson // Envelope metadata contains only strings and null.
	data, _ := json.Marshal(event)

	payload := event.Payload
	if event.projected != nil {
		payload = event.projected
	}

	// Append the retained JSON directly so full payloads keep their signed bytes.
	data = append(data[:len(data)-1], `,"payload":`...)
	data = append(data, payload...)

	return append(data, '}')
}

//nolint:tagliatelle // GitHub sends full_name.
type githubRepository struct {
	FullName *string `json:"full_name"`
}

type githubPayload struct {
	Repository githubRepository `json:"repository"`
}

// truncatedGitHub keeps filter fields at their original JSON paths.
//
//nolint:tagliatelle // GitHub sends these field names.
type truncatedGitHub struct {
	Action      *string            `json:"action,omitempty"`
	CheckRun    *githubCheck       `json:"check_run,omitempty"`
	CheckSuite  *githubCheck       `json:"check_suite,omitempty"`
	WorkflowRun *githubCheck       `json:"workflow_run,omitempty"`
	WorkflowJob *githubCheck       `json:"workflow_job,omitempty"`
	Issue       *githubItem        `json:"issue,omitempty"`
	PullRequest *githubPullRequest `json:"pull_request,omitempty"`
	Label       *githubLabel       `json:"label,omitempty"`
	Truncated   bool               `json:"truncated"`
}

type githubCheck struct {
	Name       *string `json:"name,omitempty"`
	Conclusion *string `json:"conclusion,omitempty"`
	Path       *string `json:"path,omitempty"`
}

type githubLabel struct {
	Name string `json:"name"`
}

type githubItem struct {
	Number *int64        `json:"number,omitempty"`
	Labels []githubLabel `json:"labels,omitempty"`
}

type githubPullRequest struct {
	Head   *githubHead   `json:"head,omitempty"`
	Number *int64        `json:"number,omitempty"`
	Labels []githubLabel `json:"labels,omitempty"`
}

type githubHead struct {
	SHA string `json:"sha"`
}

type githubWebhook struct {
	store     eventStore
	telemetry telemetry
	secret    []byte
	bodyCap   int
}

var errSecret = errors.New("GitHub webhook secret is required and must contain a non-whitespace character")

func newGitHubWebhook(secret []byte, bodyCap int) (*githubWebhook, error) {
	if len(bytes.TrimSpace(secret)) == 0 {
		return nil, errSecret
	}

	//nolint:exhaustruct_v5 // Serve opens and attaches the store and telemetry after validating the secret.
	return &githubWebhook{secret: secret, bodyCap: bodyCap}, nil
}

func (h *githubWebhook) ServeHTTP(response http.ResponseWriter, request *http.Request) {
	path := request.URL.EscapedPath()

	switch {
	case request.Method == http.MethodGet && path == healthPath:
		response.WriteHeader(http.StatusOK)
	case request.Method == http.MethodPost && path == webhookPath:
		h.receive(response, request)
	default:
		http.NotFound(response, request)
	}
}

func (h *githubWebhook) receive(response http.ResponseWriter, request *http.Request) {
	ctx, span := h.telemetry.tracer.Start(request.Context(), "github webhook")
	defer span.End()

	result := h.ingest(response, request.WithContext(ctx))
	h.telemetry.record(ctx, span, result.event, result.status)
	h.telemetry.logWebhook(ctx, result)

	if result.status == http.StatusRequestEntityTooLarge {
		http.Error(response, "GitHub webhook body exceeds the store limit", result.status)

		return
	}

	response.WriteHeader(result.status)
}

// ingestResult is what one POST left behind: the validated event name for
// metrics, the delivery metadata for the log line, and the response status.
type ingestResult struct {
	event     string
	meta      envelope
	status    int
	duplicate bool
}

func (h *githubWebhook) ingest(response http.ResponseWriter, request *http.Request) ingestResult {
	receivedAt := time.Now().UTC()
	signature := request.Header.Get("X-Hub-Signature-256")
	delivery := request.Header.Get(deliveryHeader)

	// The signature covers the body, not the headers, so only a well-formed
	// event name is recorded.
	event := request.Header.Get(eventHeader)

	var result ingestResult

	result.meta.Provider, result.meta.Event, result.meta.Delivery = githubProvider, event, delivery

	if !githubEvent.MatchString(event) {
		event = ""
	}

	digest, err := decodeSignature(signature)
	if err != nil {
		result.status = http.StatusUnauthorized

		return result
	}

	body, err := io.ReadAll(http.MaxBytesReader(response, request.Body, maxPayload))
	if err != nil {
		result.event, result.status = event, http.StatusBadRequest

		if _, tooLarge := errors.AsType[*http.MaxBytesError](err); tooLarge {
			result.status = http.StatusRequestEntityTooLarge
		}

		return result
	}

	if !verifySignature(h.secret, body, digest) {
		result.status = http.StatusUnauthorized

		return result
	}

	result.event = event

	err = validateEvent(event, body)
	if err != nil {
		result.status = publishStatus(err)

		return result
	}

	if !githubDelivery.MatchString(delivery) {
		result.status = http.StatusBadRequest

		return result
	}

	normalized, err := normalizeGitHub(event, delivery, receivedAt, body, h.bodyCap)
	if err != nil {
		result.status = http.StatusBadRequest

		return result
	}

	result.meta = normalized

	if event == "ping" {
		result.status = http.StatusAccepted

		return result
	}

	result.duplicate, err = h.store.publishDeduped(request.Context(), normalized)
	result.status = publishStatus(err)

	return result
}

func publishStatus(err error) int {
	switch {
	case err == nil:
		return http.StatusAccepted
	case errors.Is(err, errInvalidEvent), errors.Is(err, errEmptyPayload):
		return http.StatusBadRequest
	case errors.Is(err, nats.ErrMaxPayload):
		return http.StatusRequestEntityTooLarge
	case errors.Is(err, errBodyConflict):
		return http.StatusConflict
	default:
		return http.StatusServiceUnavailable
	}
}

var errSignature = errors.New("invalid GitHub signature")

func decodeSignature(header string) ([]byte, error) {
	signature, ok := strings.CutPrefix(header, "sha256=")
	if !ok || len(signature) != hex.EncodedLen(sha256.Size) {
		return nil, errSignature
	}

	digest, err := hex.DecodeString(signature)
	if err != nil {
		return nil, errSignature
	}

	return digest, nil
}

func verifySignature(secret, body, signature []byte) bool {
	mac := hmac.New(sha256.New, secret)
	_, _ = mac.Write(body)

	return hmac.Equal(mac.Sum(nil), signature)
}

func normalizeGitHub(event, delivery string, receivedAt time.Time, body []byte, bodyCap int) (envelope, error) {
	var scope githubPayload

	err := json.Unmarshal(body, &scope)
	if err != nil {
		return envelope{}, fmt.Errorf("decode GitHub payload: %w", err)
	}

	message := envelope{
		Type:       eventEnvelopeType,
		Provider:   githubProvider,
		Event:      event,
		Delivery:   delivery,
		Repository: scope.Repository.FullName,
		ReceivedAt: receivedAt.Format(time.RFC3339Nano),
		Payload:    body,
		projected:  nil,
	}

	if len(body) > bodyCap {
		message.projected, err = truncateGitHub(body)
	}

	return message, err
}

func truncateGitHub(body []byte) ([]byte, error) {
	var payload truncatedGitHub

	err := json.Unmarshal(body, &payload)
	if err != nil {
		return nil, fmt.Errorf("decode GitHub filter fields: %w", err)
	}

	payload.Truncated = true

	//nolint:errcheck,errchkjson // The retained fields have fixed JSON types.
	data, _ := json.Marshal(payload)

	return data, nil
}
