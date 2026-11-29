// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package store

import "context"

type ownerKey struct{}

// WithOwner returns a context that names the queue entry being recorded, so a
// claim made for it is tied to that entry. Claim keys with ClaimMilestoneFor.
func WithOwner(ctx context.Context, seq uint64) context.Context {
	return context.WithValue(ctx, ownerKey{}, seq)
}

// OwnerFrom returns the queue entry that WithOwner set, if any.
func OwnerFrom(ctx context.Context) (uint64, bool) {
	seq, ok := ctx.Value(ownerKey{}).(uint64)

	return seq, ok
}
