// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package ghclient

import (
	"context"
	"errors"
	"fmt"

	"go.tbhb.dev/tbhbdev/factory/support/githubapp/budget"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/domain/reconcile"
)

// Reader adapts a Client to the reader port that reconcile owns.
type Reader struct {
	client *Client
}

// NewReader returns a reader over the client.
func NewReader(client *Client) *Reader {
	return &Reader{client: client}
}

// Get reads one target and reports a failure in the terms of reconcile.
func (r *Reader) Get(ctx context.Context, priority budget.Priority, target string) (*reconcile.Response, error) {
	resp, err := r.client.Get(ctx, priority, target)
	if err != nil {
		return nil, translate(err)
	}

	return &reconcile.Response{ETag: resp.ETag, Next: resp.Next, Body: resp.Body, Status: resp.Status}, nil
}

// translate maps the client's failures that reconcile tells apart.
func translate(err error) error {
	if status, ok := errors.AsType[*StatusError](err); ok {
		return fmt.Errorf("read: %w", &reconcile.StatusError{Path: status.Path, Status: status.Status})
	}

	if errors.Is(err, ErrTokenSource) {
		return fmt.Errorf("read: %w: %w", reconcile.ErrTokenSource, err)
	}

	if errors.Is(err, ErrGaveUp) {
		return fmt.Errorf("read: %w: %w", reconcile.ErrGaveUp, err)
	}

	return fmt.Errorf("read: %w", err)
}
