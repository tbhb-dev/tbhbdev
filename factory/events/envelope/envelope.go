// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package envelope defines the event envelope, its subject, the event and
// delivery patterns, and the body hash.
package envelope

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"regexp"
	"strings"
	"unicode"
)

const (
	// Type is the value of the envelope's type field.
	Type = "event"
	// GrafanaProvider names the provider whose events are dotted.
	GrafanaProvider = "grafana"
	// BodyHashHeader is the message header that carries the body hash.
	BodyHashHeader = "Event-Body-SHA256"

	subjectPrefix   = "events."
	encodedFields   = 6
	repositoryField = 4
)

var (
	// ErrInvalidEvent means the event name is not a single subject token.
	ErrInvalidEvent = errors.New("event name must be a single subject token without wildcards or whitespace")
	// ErrEmptyPayload means the payload has no bytes.
	ErrEmptyPayload = errors.New("event payload must not be empty")

	githubEvent    = regexp.MustCompile(`^[a-z][a-z0-9_]{0,63}$`)
	githubDelivery = regexp.MustCompile(`^[A-Za-z0-9_-]{1,128}$`)
)

// Envelope is one event as stored and delivered.
type Envelope struct {
	Type       string
	Provider   string
	Event      string
	Delivery   string
	Repository *string
	ReceivedAt string
	// Payload is the provider body, kept as the bytes that were signed.
	Payload []byte
	// Projected replaces Payload in the encoding when it is not nil.
	Projected []byte
}

// Encode returns the envelope as JSON with the payload appended as it is, so
// a full payload keeps its signed bytes.
func (e Envelope) Encode() ([]byte, error) {
	var repository string
	if e.Repository != nil {
		repository = *e.Repository
	}

	fields := make([]string, 0, encodedFields)

	for _, value := range []string{e.Type, e.Provider, e.Event, e.Delivery, repository, e.ReceivedAt} {
		quoted, err := json.Marshal(value)
		if err != nil {
			return nil, fmt.Errorf("encode envelope field: %w", err)
		}

		fields = append(fields, string(quoted))
	}

	if e.Repository == nil {
		fields[repositoryField] = "null"
	}

	payload := e.Payload
	if e.Projected != nil {
		payload = e.Projected
	}

	return []byte(`{"type":` + fields[0] + `,"provider":` + fields[1] + `,"event":` + fields[2] +
		`,"delivery":` + fields[3] + `,"repository":` + fields[repositoryField] +
		`,"received_at":` + fields[5] + `,"payload":` + string(payload) + "}"), nil
}

// Subject returns the subject the envelope is published on.
func (e Envelope) Subject() string {
	return subjectPrefix + e.Provider + "." + e.Event
}

// DeliveryKey returns the key that deduplicates deliveries of the envelope.
func (e Envelope) DeliveryKey() string {
	return e.Provider + ":" + e.Delivery
}

// Validate checks that the envelope's event can be a subject token and that
// the payload is not empty. Grafana's dotted names are checked with the dots
// replaced by underscores, as the store does.
func (e Envelope) Validate() error {
	name := e.Event
	if e.Provider == GrafanaProvider {
		name = strings.ReplaceAll(name, ".", "_")
	}

	if name == "" || strings.ContainsAny(name, ".*>") || strings.ContainsFunc(name, unicode.IsSpace) {
		return ErrInvalidEvent
	}

	if len(e.Payload) == 0 {
		return ErrEmptyPayload
	}

	return nil
}

// Filter returns the subject filter for the provider and event. An empty
// provider or event matches any, and the two empty match every event.
func Filter(provider, event string) (string, error) {
	for _, token := range []string{provider, event} {
		if strings.ContainsAny(token, ".*>") || strings.ContainsFunc(token, unicode.IsSpace) {
			return "", ErrInvalidEvent
		}
	}

	switch {
	case provider == "" && event == "":
		return subjectPrefix + ">", nil
	case provider == "":
		return subjectPrefix + "*." + event, nil
	case event == "":
		return subjectPrefix + provider + ".*", nil
	default:
		return subjectPrefix + provider + "." + event, nil
	}
}

// BodyHash returns the lowercase hex SHA-256 of the payload.
func BodyHash(payload []byte) string {
	sum := sha256.Sum256(payload)

	return hex.EncodeToString(sum[:])
}

// ValidGitHubEvent reports whether name is a well-formed GitHub event name.
func ValidGitHubEvent(name string) bool {
	return githubEvent.MatchString(name)
}

// ValidGitHubDelivery reports whether id is a well-formed GitHub delivery ID.
func ValidGitHubDelivery(id string) bool {
	return githubDelivery.MatchString(id)
}
