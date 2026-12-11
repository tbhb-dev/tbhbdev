// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package intake verifies incoming webhook deliveries and hands them to the store.
package intake

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"errors"
	"time"

	"go.tbhb.dev/tbhbdev/factory/events/envelope"
)

// Store persists a verified event and treats a matching retry as success.
type Store func(context.Context, envelope.Envelope) error

var (
	// ErrPayload reports invalid webhook fields or metadata.
	ErrPayload = errors.New("invalid webhook payload")
	// ErrBodyConflict means another body already used the delivery ID.
	ErrBodyConflict = errors.New("delivery ID already has a different body")
	// ErrStoreLimit means the event body exceeds the store limit.
	ErrStoreLimit = errors.New("event exceeds the store limit")
)

// CheckMAC verifies the SHA-256 digest of the received bytes.
func CheckMAC(secret, body, digest []byte) bool {
	mac := hmac.New(sha256.New, secret)
	_, _ = mac.Write(body)

	return hmac.Equal(mac.Sum(nil), digest)
}

// GitHub sends the authenticated request bytes to the store, with the
// delivery metadata, as they were received. A ping is stored like any event.
func GitHub(ctx context.Context, store Store, event, delivery string, body []byte, receivedAt time.Time) error {
	if !envelope.ValidGitHubEvent(event) || !envelope.ValidGitHubDelivery(delivery) || len(body) == 0 {
		return ErrPayload
	}

	return store(ctx, envelope.Envelope{
		Provider:   "github",
		Event:      event,
		Delivery:   delivery,
		ReceivedAt: receivedAt.Format(time.RFC3339Nano),
		Payload:    body,
	})
}
