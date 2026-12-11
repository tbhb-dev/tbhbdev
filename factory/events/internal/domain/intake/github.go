// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package intake verifies incoming webhook deliveries and hands them to the store.
package intake

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/repofilter"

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

// GitHub holds the policy and dependencies for authenticated GitHub deliveries.
type GitHub struct {
	Store        Store
	Logger       *slog.Logger
	Repositories repofilter.Filter
}

// Ingest sends the unchanged bytes of accepted GitHub deliveries to the store.
func (g GitHub) Ingest(ctx context.Context, event, delivery string, body []byte, receivedAt time.Time) error {
	if !envelope.ValidGitHubEvent(event) || !envelope.ValidGitHubDelivery(delivery) || len(body) == 0 {
		return ErrPayload
	}

	var fields map[string]json.RawMessage

	err := json.Unmarshal(body, &fields)
	if err != nil {
		return fmt.Errorf("%w: decode GitHub payload: %w", ErrPayload, err)
	}

	var scope map[string]json.RawMessage

	if raw, found := fields["repository"]; found {
		err = json.Unmarshal(raw, &scope)
	}

	if err != nil {
		return fmt.Errorf("%w: decode GitHub repository: %w", ErrPayload, err)
	}

	var repository *string

	if scope != nil {
		repository = new(string)
	}

	if name, found := scope["full_name"]; found {
		err = json.Unmarshal(name, repository)
		if err != nil {
			return fmt.Errorf("%w: decode GitHub repository name: %w", ErrPayload, err)
		}
	}

	if repository != nil && !g.Repositories.Allows(*repository) {
		g.Logger.InfoContext(ctx, "dropped GitHub delivery outside configured repositories",
			"repository", *repository, "delivery", delivery)

		return nil
	}

	return g.Store(ctx, envelope.Envelope{
		Provider:   "github",
		Event:      event,
		Delivery:   delivery,
		ReceivedAt: receivedAt.Format(time.RFC3339Nano),
		Payload:    body,
	})
}
