// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package recorder

import (
	"context"
	"fmt"

	"github.com/tbhb-dev/tbhbdev/factory/github-metrics/internal/store"
)

// ownedLedger is a Ledger that can tie a claim to the queue entry that made it.
// The store satisfies it.
type ownedLedger interface {
	// ClaimMilestoneFor also returns true when the same owner holds the key.
	ClaimMilestoneFor(key string, owner uint64) (bool, error)
}

// claim claims a key. While recording a queue entry, the claim belongs to that
// entry, so a replay of it after a crash before export wins the claim and
// records again. Other callers get a plain claim.
func (r *Recorder) claim(ctx context.Context, key string) (bool, error) {
	owner, ok := store.OwnerFrom(ctx)

	owned, capable := r.ledger.(ownedLedger)
	if ok && capable {
		claimed, err := owned.ClaimMilestoneFor(key, owner)
		if err != nil {
			return false, fmt.Errorf("claim owned milestone: %w", err)
		}

		return claimed, nil
	}

	claimed, err := r.ledger.ClaimMilestone(key)
	if err != nil {
		return false, fmt.Errorf("claim milestone: %w", err)
	}

	return claimed, nil
}
