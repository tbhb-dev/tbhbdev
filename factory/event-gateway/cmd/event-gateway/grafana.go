// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"regexp"
	"strings"
	"time"
)

const (
	grafanaProvider    = "grafana"
	grafanaPath        = "/webhooks/grafana"
	grafanaEnv         = "GRAFANA_WEBHOOK_SECRET"
	grafanaSignature   = "X-Grafana-Alerting-Signature"
	grafanaBodyCap     = 1 << 20
	grafanaMaxAlerts   = 100
	grafanaDeliveryLen = 16
)

var (
	errGrafanaSecret = errors.New("the Grafana webhook secret is required and must contain a non-whitespace character")

	grafanaScopeValue = regexp.MustCompile(`^[A-Za-z0-9_.-]{1,100}$`)

	errSkipped = errors.New("alert has no storable status or scope")
)

// grafanaHandler returns nil when no source enables the route. Once any source
// is present, an empty, blank or unreadable secret fails startup.
func (cfg *serveConfig) grafanaHandler() (*grafanaWebhook, error) {
	_, fromEnv := os.LookupEnv(grafanaEnv)
	if cfg.grafSecret == nil && cfg.grafFile == nil && !fromEnv {
		return nil, nil //nolint:nilnil // A nil handler means the route is disabled.
	}

	secret, err := readSecret(cfg.grafSecret, cfg.grafFile, grafanaEnv)
	if err != nil {
		return nil, err
	}

	return newGrafanaWebhook(secret)
}

// grafanaWebhook serves the Grafana route and passes every other path on.
type grafanaWebhook struct {
	next      http.Handler
	store     eventStore
	telemetry telemetry
	secret    []byte
}

func newGrafanaWebhook(secret []byte) (*grafanaWebhook, error) {
	if len(bytes.TrimSpace(secret)) == 0 {
		return nil, errGrafanaSecret
	}

	//nolint:exhaustruct_v5 // Serve opens and attaches the store, telemetry and next handler after validating the secret.
	return &grafanaWebhook{secret: secret}, nil
}

// withGrafana puts the Grafana route in front of the GitHub handler when enabled.
func withGrafana(grafana *grafanaWebhook, github http.Handler, store eventStore, signals telemetry) http.Handler {
	if grafana == nil {
		return github
	}

	grafana.store, grafana.telemetry, grafana.next = store, signals, github

	return grafana
}

func (h *grafanaWebhook) ServeHTTP(response http.ResponseWriter, request *http.Request) {
	if request.URL.EscapedPath() != grafanaPath {
		h.next.ServeHTTP(response, request)

		return
	}

	if request.Method != http.MethodPost {
		response.WriteHeader(http.StatusMethodNotAllowed)

		return
	}

	ctx, span := h.telemetry.tracer.Start(request.Context(), "grafana webhook")
	defer span.End()

	result := h.ingest(response, request.WithContext(ctx))
	h.telemetry.record(ctx, span, result.event, result.status)
	h.telemetry.logWebhook(ctx, result)
	response.WriteHeader(result.status)
}

func (h *grafanaWebhook) ingest(response http.ResponseWriter, request *http.Request) ingestResult {
	receivedAt := time.Now().UTC()

	var result ingestResult

	result.event = "alert"
	result.meta.Provider, result.meta.Event = grafanaProvider, "alert"

	if request.ContentLength > grafanaBodyCap {
		result.status = http.StatusRequestEntityTooLarge

		return result
	}

	// The decoder accepts either hex case and rejects any other character.
	digest, err := hex.DecodeString(request.Header.Get(grafanaSignature))
	if err != nil || len(digest) != sha256.Size {
		result.status = http.StatusUnauthorized

		return result
	}

	body, err := io.ReadAll(http.MaxBytesReader(response, request.Body, grafanaBodyCap))
	if _, tooLarge := errors.AsType[*http.MaxBytesError](err); tooLarge {
		result.status = http.StatusRequestEntityTooLarge

		return result
	}

	if err != nil {
		result.status = http.StatusBadRequest

		return result
	}

	if !verifySignature(h.secret, body, digest) {
		result.status = http.StatusUnauthorized

		return result
	}

	var alerts struct {
		Alerts []json.RawMessage `json:"alerts"`
	}

	err = json.Unmarshal(body, &alerts)
	if err != nil || len(alerts.Alerts) == 0 || len(alerts.Alerts) > grafanaMaxAlerts {
		result.status = http.StatusBadRequest

		return result
	}

	h.publishAlerts(request.Context(), body, alerts.Alerts, receivedAt, &result)

	return result
}

func (h *grafanaWebhook) publishAlerts(
	ctx context.Context,
	body []byte,
	alerts []json.RawMessage,
	receivedAt time.Time,
	result *ingestResult,
) {
	published := false

	for index, raw := range alerts {
		message, skip := normalizeGrafana(raw, grafanaDelivery(body, index), receivedAt)
		if skip != nil {
			continue
		}

		if !published {
			result.meta, result.duplicate, published = message, true, true
		}

		dup, pubErr := h.store.publishDeduped(ctx, message)
		if pubErr != nil {
			result.meta, result.status, result.duplicate = message, publishStatus(pubErr), false

			return
		}

		if !dup {
			result.duplicate = false
		}
	}

	result.status = http.StatusAccepted
}

// grafanaDelivery names an alert by the body and its position, so a retried
// body keeps its IDs.
func grafanaDelivery(body []byte, index int) string {
	sum := sha256.Sum256(fmt.Appendf(nil, "%s:%d", body, index))

	return "gf-" + hex.EncodeToString(sum[:grafanaDeliveryLen])
}

// normalizeGrafana fails with errSkipped for an alert that is skipped.
func normalizeGrafana(raw json.RawMessage, delivery string, receivedAt time.Time) (envelope, error) {
	var entry map[string]any

	err := json.Unmarshal(raw, &entry)
	if err != nil {
		return envelope{}, errSkipped
	}

	status := text(entry, "status")
	labels, _ := entry["labels"].(map[string]any) //nolint:errcheck // A labels value that is not an object has no scope.
	kind, scopeID := "", ""

	for _, scope := range [][2]string{{"host_name", "hosts"}, {"agent_account", "capacity"}} {
		if id := text(labels, scope[0]); grafanaScopeValue.MatchString(id) {
			kind, scopeID = scope[1], id

			break
		}
	}

	if (status != "firing" && status != "resolved") || kind == "" {
		return envelope{}, errSkipped
	}

	payload := map[string]string{"status": status, "scope": scopeID, "kind": kind}
	for _, name := range []string{"alertname", "severity", "service", "mountpoint"} {
		setString(payload, name, labels, name)
	}

	if annotations, ok := entry["annotations"].(map[string]any); ok {
		setString(payload, "summary", annotations, "summary")
	}

	for name, key := range map[string]string{
		"value": "valueString", "starts_at": "startsAt", "ends_at": "endsAt", "fingerprint": "fingerprint",
	} {
		setString(payload, name, entry, key)
	}

	for _, key := range []string{"panelURL", "dashboardURL"} {
		if isWebLink(text(entry, key)) {
			payload["html_url"] = text(entry, key)

			break
		}
	}

	//nolint:errcheck,errchkjson // The payload holds only strings.
	data, _ := json.Marshal(payload)
	repository := kind + "/" + scopeID

	return envelope{
		Type:       eventEnvelopeType,
		Provider:   grafanaProvider,
		Event:      "alert." + status,
		Delivery:   delivery,
		Repository: &repository,
		ReceivedAt: receivedAt.Format(time.RFC3339Nano),
		Payload:    data,
		projected:  nil,
	}, nil
}

func isWebLink(link string) bool {
	lower := strings.ToLower(link)

	return strings.HasPrefix(lower, "http://") || strings.HasPrefix(lower, "https://")
}

// text returns a string value, or "" for an absent or non-string one.
func text(src map[string]any, key string) string {
	if value, ok := src[key].(string); ok {
		return value
	}

	return ""
}

// setString copies a string value; absent and non-string values stay out.
func setString(dst map[string]string, name string, src map[string]any, key string) {
	if value, ok := src[key].(string); ok {
		dst[name] = value
	}
}
