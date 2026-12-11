// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package tail is the tail leaf: it prints the headers of the stored events.
package tail

import (
	"context"
	"errors"
	"fmt"
	"strconv"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/errs"
	"go.tbhb.dev/tbhbdev/factory/support/output"

	"go.tbhb.dev/tbhbdev/factory/events/internal/adapters/jetstream"
)

var errFrom = errors.New("--from takes a sequence or an RFC 3339 timestamp")

// Options are the flags of the leaf.
type Options struct {
	// URL and Creds say where and as whom to read.
	URL, Creds string
	// Provider and Event filter the subject.
	Provider, Event string
	// From is a stream sequence or an RFC 3339 timestamp, or empty for the oldest event.
	From string
	// Follow keeps printing new events.
	Follow bool
}

// Run prints one line per event, or one JSON object in JSON mode.
func Run(ctx context.Context, writer output.Writer, options Options) error {
	query := jetstream.Query{Provider: options.Provider, Event: options.Event, Follow: options.Follow}

	if options.From != "" {
		sequence, err := strconv.ParseUint(options.From, 10, 64)
		if err != nil {
			query.Time, err = time.Parse(time.RFC3339, options.From)
			if err != nil {
				return &errs.FlagError{Err: fmt.Errorf("%w: %q", errFrom, options.From)}
			}
		}

		query.Sequence = sequence
	}

	err := jetstream.Tail(ctx, jetstream.Source{URL: options.URL, Creds: options.Creds}, query, func(e jetstream.Entry) error {
		text := fmt.Sprintf("%d %s %s %s", e.Sequence, e.Subject, e.Delivery, e.BodyHash)

		return writer.Result(text, map[string]any{
			"sequence": e.Sequence, "subject": e.Subject, "stored": e.Stored,
			"delivery": e.Delivery, "body_sha256": e.BodyHash,
		})
	})
	if err != nil {
		return fmt.Errorf("tail: %w", err)
	}

	return nil
}
