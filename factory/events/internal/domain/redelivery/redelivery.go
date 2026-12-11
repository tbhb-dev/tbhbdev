// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package redelivery decides which failed webhook deliveries GitHub is asked
// to send again. GitHub does not retry a failed delivery and keeps the log for
// three days, so a pass lists the deliveries newer than its checkpoint and
// requests a new attempt for each one that did not get a 2xx answer.
package redelivery

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"time"
)

// The bounds of one pass. The hourly bound is the budget of the GitHub port.
const (
	// Lookback is how far back a pass with no checkpoint lists.
	Lookback = time.Hour
	// MaxPages is the most pages of deliveries a pass lists.
	MaxPages = 10
	// MaxRedeliveries is the most redelivery requests a pass sends.
	MaxRedeliveries = 20
)

var (
	// ErrStopped means the GitHub budget has stopped all work: the floor was
	// reached or GitHub answered with a Retry-After wait.
	ErrStopped = errors.New("github budget stopped the sweep")
	// ErrTooLarge means GitHub refused a redelivery as too large. It is a
	// failure of that delivery that no later pass retries.
	ErrTooLarge = errors.New("delivery is too large to redeliver")
)

// Delivery is one entry of a webhook's delivery log. IDs grow with time.
type Delivery struct {
	DeliveredAt time.Time
	ID          int64
	StatusCode  int
}

// Page is one page of the log, newest first. Next is empty on the last page.
type Page struct {
	Next       string
	Deliveries []Delivery
}

// GitHub lists a webhook's deliveries and requests redelivery of one.
type GitHub interface {
	// List returns the page after cursor, or the first page for an empty cursor.
	List(ctx context.Context, cursor string) (Page, error)
	// Redeliver requests a new attempt. It returns ErrStopped or ErrTooLarge
	// where they apply.
	Redeliver(ctx context.Context, id int64) error
}

// Checkpoint keeps the ID of the last delivery a pass checked, zero if none.
type Checkpoint interface {
	Load(ctx context.Context) (int64, error)
	Save(ctx context.Context, id int64) error
}

// Result reports what a pass did.
type Result struct {
	// TooLarge lists the deliveries GitHub refused as too large.
	TooLarge    []int64
	Redelivered int
}

// Pass runs one sweep. It lists back to the checkpoint, or to the lookback
// without one, then checks the deliveries from the oldest, and saves the ID of
// the last one it checked. A bound or a stop while redelivering ends the pass
// early and keeps the progress; the next pass continues from the saved ID. A
// stop while listing checks nothing and keeps the old checkpoint. Any other failure
// returns an error and keeps the old checkpoint.
func Pass(ctx context.Context, github GitHub, checkpoint Checkpoint, now time.Time) (Result, error) {
	var result Result

	since, err := checkpoint.Load(ctx)
	if err != nil {
		return result, fmt.Errorf("load checkpoint: %w", err)
	}

	window, err := list(ctx, github, since, now.Add(-Lookback))
	if errors.Is(err, ErrStopped) {
		// The listing is newest first, so a partial window lacks the older
		// deliveries. Checking it would move the checkpoint past them.
		return result, nil
	}

	if err != nil {
		return result, err
	}

	slices.SortFunc(window, func(a, b Delivery) int { return int(a.ID - b.ID) })

	last := since
	requests := 0

	for _, delivery := range window {
		if delivery.StatusCode >= 200 && delivery.StatusCode < 300 {
			last = delivery.ID

			continue
		}

		if requests == MaxRedeliveries {
			break
		}

		requests++

		err = github.Redeliver(ctx, delivery.ID)

		switch {
		case errors.Is(err, ErrStopped):
			return result, save(ctx, checkpoint, last, since)
		case errors.Is(err, ErrTooLarge):
			result.TooLarge = append(result.TooLarge, delivery.ID)
		case err != nil:
			return result, fmt.Errorf("redeliver %d: %w", delivery.ID, err)
		default:
			result.Redelivered++
		}

		last = delivery.ID
	}

	return result, save(ctx, checkpoint, last, since)
}

// list returns the deliveries newer than since. Without a checkpoint it stops
// at the first delivery older than the lookback. The page bound ends the
// listing and returns what was listed. A stop returns ErrStopped and no
// deliveries, because the listing is newest first and a partial one is missing
// the older deliveries.
func list(ctx context.Context, github GitHub, since int64, lookback time.Time) ([]Delivery, error) {
	var window []Delivery

	cursor := ""

	for range MaxPages {
		page, err := github.List(ctx, cursor)
		if err != nil {
			return nil, fmt.Errorf("list deliveries: %w", err)
		}

		for _, delivery := range page.Deliveries {
			if delivery.ID <= since || (since == 0 && delivery.DeliveredAt.Before(lookback)) {
				return window, nil
			}

			window = append(window, delivery)
		}

		if page.Next == "" {
			break
		}

		cursor = page.Next
	}

	return window, nil
}

func save(ctx context.Context, checkpoint Checkpoint, last, since int64) error {
	if last == since {
		return nil
	}

	err := checkpoint.Save(ctx, last)
	if err != nil {
		return fmt.Errorf("save checkpoint: %w", err)
	}

	return nil
}
