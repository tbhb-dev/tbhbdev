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
	"time"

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

// The projected fields retain the protocol spelling and their original JSON paths.
//
//nolint:tagliatelle // GitHub defines these names.
type githubProjection struct {
	Action      *string      `json:"action,omitempty"`
	After       *string      `json:"after,omitempty"`
	CheckRun    *githubCheck `json:"check_run,omitempty"`
	CheckSuite  *githubCheck `json:"check_suite,omitempty"`
	WorkflowRun *githubCheck `json:"workflow_run,omitempty"`
	WorkflowJob *githubCheck `json:"workflow_job,omitempty"`
	Issue       *githubItem  `json:"issue,omitempty"`
	PullRequest *githubItem  `json:"pull_request,omitempty"`
	Label       *githubLabel `json:"label,omitempty"`
	Sender      *struct {
		Login *string `json:"login,omitempty"`
	} `json:"sender,omitempty"`
	Truncated bool `json:"truncated"`
}

type githubCheck struct {
	Name       *string `json:"name,omitempty"`
	Conclusion *string `json:"conclusion,omitempty"`
	Path       *string `json:"path,omitempty"`
	HeadSHA    *string `json:"head_sha,omitempty"` //nolint:tagliatelle // GitHub defines this name.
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

// GitHub normalizes authenticated bytes and sends the envelope to the store.
// A ping is validated without producing an event.
func GitHub(ctx context.Context, store Store, event, delivery string, body []byte, receivedAt time.Time) error {
	if !envelope.ValidGitHubEvent(event) || !envelope.ValidGitHubDelivery(delivery) {
		return ErrPayload
	}

	var scope struct {
		Repository struct {
			FullName *string `json:"full_name"` //nolint:tagliatelle // GitHub defines this name.
		} `json:"repository"`
	}

	err := json.Unmarshal(body, &scope)
	if err != nil {
		return fmt.Errorf("%w: decode GitHub repository: %w", ErrPayload, err)
	}

	var projected []byte

	if len(body) > projectionThreshold {
		var fields githubProjection

		err = json.Unmarshal(body, &fields)
		if err != nil {
			return fmt.Errorf("%w: decode GitHub routing fields: %w", ErrPayload, err)
		}

		fields.Truncated = true

		//nolint:errcheck,errchkjson // The projection contains only fixed JSON types.
		projected, _ = json.Marshal(fields)
	}

	if event == "ping" {
		return nil
	}

	return store(ctx, envelope.Envelope{
		Type:       envelope.Type,
		Provider:   "github",
		Event:      event,
		Delivery:   delivery,
		Repository: scope.Repository.FullName,
		ReceivedAt: receivedAt.Format(time.RFC3339Nano),
		Payload:    body,
		Projected:  projected,
	})
}
