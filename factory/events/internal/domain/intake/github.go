// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package intake verifies and normalizes incoming webhook deliveries.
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

const projectionThreshold = 960 << 10

// Store persists a verified event and treats a matching retry as success.
type Store func(context.Context, envelope.Envelope) error

var (
	// ErrPayload reports invalid webhook fields or metadata.
	ErrPayload = errors.New("invalid webhook payload")
	// ErrBodyConflict means another body already used the delivery ID.
	ErrBodyConflict = errors.New("delivery ID already has a different body")
	// ErrStoreLimit means the encoded event exceeds the store limit.
	ErrStoreLimit = errors.New("event exceeds the store limit")
)

// CheckMAC verifies the SHA-256 digest of the received bytes.
func CheckMAC(secret, body, digest []byte) bool {
	mac := hmac.New(sha256.New, secret)
	_, _ = mac.Write(body)

	return hmac.Equal(mac.Sum(nil), digest)
}

type githubCheck map[string]string

func (check *githubCheck) UnmarshalJSON(data []byte) error {
	var fields map[string]json.RawMessage

	err := json.Unmarshal(data, &fields)
	if err != nil {
		return fmt.Errorf("decode GitHub check: %w", err)
	}

	*check = make(githubCheck)

	for _, name := range []string{"name", "conclusion", "path", "head_sha"} {
		raw, found := fields[name]
		if !found {
			continue
		}

		var value *string

		err = json.Unmarshal(raw, &value)
		if err != nil {
			return fmt.Errorf("decode GitHub check field %s: %w", name, err)
		}

		if value != nil {
			(*check)[name] = *value
		}
	}

	return nil
}

type githubItem struct {
	Head *struct {
		SHA *string `json:"sha,omitempty"`
	} `json:"head,omitempty"`
	Number *int64        `json:"number,omitempty"`
	Labels []githubLabel `json:"labels,omitempty"`
}

type githubLabel struct {
	Name *string `json:"name,omitempty"`
}

// GitHub holds the policy and dependencies for authenticated GitHub deliveries.
type GitHub struct {
	Store        Store
	Logger       *slog.Logger
	Repositories repofilter.Filter
}

// Ingest normalizes authenticated bytes and sends accepted envelopes to the store.
// A ping is validated without producing an event.
func (g GitHub) Ingest(ctx context.Context, event, delivery string, body []byte, receivedAt time.Time) error {
	if !envelope.ValidGitHubEvent(event) || !envelope.ValidGitHubDelivery(delivery) {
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

	var projected []byte

	if len(body) > projectionThreshold {
		projected, err = projectGitHub(fields)
		if err != nil {
			return fmt.Errorf("%w: %w", ErrPayload, err)
		}
	}

	if event == "ping" {
		return nil
	}

	return g.Store(ctx, envelope.Envelope{
		Type:       envelope.Type,
		Provider:   "github",
		Event:      event,
		Delivery:   delivery,
		Repository: repository,
		ReceivedAt: receivedAt.Format(time.RFC3339Nano),
		Payload:    body,
		Projected:  projected,
	})
}

// projectGitHub selects the routing fields at their original JSON paths.
func projectGitHub(fields map[string]json.RawMessage) ([]byte, error) {
	projected := map[string]any{"truncated": true}

	for name, dest := range map[string]any{
		"action": new(string), "after": new(string),
		"check_run": new(githubCheck), "check_suite": new(githubCheck),
		"workflow_job": new(githubCheck), "workflow_run": new(githubCheck),
		"issue": new(githubItem), "pull_request": new(githubItem), "label": new(githubLabel),
		"sender": new(struct {
			Login *string `json:"login,omitempty"`
		}),
	} {
		raw, found := fields[name]
		if !found || string(raw) == "null" {
			continue
		}

		err := json.Unmarshal(raw, dest)
		if err != nil {
			return nil, fmt.Errorf("decode GitHub routing field %s: %w", name, err)
		}

		projected[name] = dest
	}

	result, err := json.Marshal(projected)
	if err != nil {
		return nil, fmt.Errorf("encode GitHub routing fields: %w", err)
	}

	return result, nil
}
