// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package memory selects the store memories a harness loads. The store is a port: the package
// reads it through Store only.
package memory

import (
	"context"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/pendingnote"
)

// Entry is one memory file in the store. Public is true when the file passes the private scan.
type Entry struct {
	Path   string
	Public bool
}

// Store is the port to the memory store and the account's inbox of pending records.
type Store interface {
	Entries(ctx context.Context) ([]Entry, error)
	Pending(ctx context.Context) ([]pendingnote.Pending, error)
}
