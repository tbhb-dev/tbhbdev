// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package envelope defines the event envelope, its headers and subject, the
// size limits, the event and delivery patterns, and the body hash.
package envelope

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"regexp"
	"strings"
	"unicode"
)

const (
	// GrafanaProvider names the provider whose events are dotted.
	GrafanaProvider = "grafana"
	// BodyHashHeader is the message header that carries the body hash.
	BodyHashHeader = "Event-Body-SHA256"
	// ProviderHeader names the event provider.
	ProviderHeader = "Event-Provider"
	// NameHeader names the provider's event type.
	NameHeader = "Event-Name"
	// DeliveryHeader carries the provider's delivery ID.
	DeliveryHeader = "Event-Delivery"
	// ReceivedAtHeader carries the time the gateway received the delivery.
	ReceivedAtHeader = "Event-Received-At"

	// MaxMessage is the largest message the stream and the server accept.
	MaxMessage = 26 << 20
	// HeaderReserve is the part of MaxMessage kept for headers.
	HeaderReserve = 64 << 10
	// MaxBody is the largest body that can be published with its headers.
	MaxBody = MaxMessage - HeaderReserve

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

// Envelope is one verified delivery: its metadata and the exact request bytes.
type Envelope struct {
	Provider   string
	Event      string
	Delivery   string
	ReceivedAt string
	// Payload is the provider body, kept as the bytes that were signed.
	Payload []byte
}

// Headers returns the message headers that carry the delivery metadata, so
// the body stays the request bytes. The envelope exists only for a request
// whose signature was verified.
func (e Envelope) Headers() map[string]string {
	return map[string]string{
		ProviderHeader:             e.Provider,
		NameHeader:                 e.Event,
		DeliveryHeader:             e.Delivery,
		ReceivedAtHeader:           e.ReceivedAt,
		"Event-Signature-Verified": "true",
		BodyHashHeader:             BodyHash(e.Payload),
	}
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
