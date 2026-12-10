// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package envelope defines the event envelope, its subject, the event and
// delivery patterns, and the body hash.
package envelope

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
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

	subjectPrefix = "events."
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
//
//nolint:tagliatelle // The envelope uses the gateway protocol field names.
type Envelope struct {
	Type       string  `json:"type"`
	Provider   string  `json:"provider"`
	Event      string  `json:"event"`
	Delivery   string  `json:"delivery"`
	Repository *string `json:"repository"`
	ReceivedAt string  `json:"received_at"`
	// Payload is the provider body, kept as the bytes that were signed.
	Payload []byte `json:"-"`
	// Projected replaces Payload in the encoding when it is not nil.
	Projected []byte `json:"-"`
}

// Encode returns the envelope as JSON with the payload appended as it is.
func (e Envelope) Encode() []byte {
	//nolint:errcheck,errchkjson // Envelope metadata contains only strings and null.
	data, _ := json.Marshal(e)

	payload := e.Payload
	if e.Projected != nil {
		payload = e.Projected
	}

	// Append the retained JSON directly so full payloads keep their signed bytes.
	data = append(bytes.TrimSuffix(data, []byte("}")), `,"payload":`...)
	data = append(data, payload...)

	return append(data, '}')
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
