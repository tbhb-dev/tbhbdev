// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package memory selects the store memories a harness loads. The store is a port: the package
// reads it through Store only.
package memory

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
)

// Action is what a pending record asks of the store.
type Action string

// The actions a pending record can carry.
const (
	Create Action = "create"
	Edit   Action = "edit"
	Delete Action = "delete"
)

const idBytes = 6

// Entry is one memory file in the store. Public is true when the file passes the private scan.
type Entry struct {
	Path   string
	Public bool
}

// Pending is a recorded change the hourly propagation run has not sent to the store yet.
type Pending struct {
	Action Action
	Path   string
	Body   string
}

// Store is the port to the memory store and the account's inbox of pending records.
type Store interface {
	Entries(ctx context.Context) ([]Entry, error)
	Pending(ctx context.Context) ([]Pending, error)
}

// ID returns a stable short name for the record: the same change always has the same ID.
func (p Pending) ID() string {
	sum := sha256.Sum256([]byte(string(p.Action) + "\x00" + p.Path + "\x00" + p.Body))

	return hex.EncodeToString(sum[:idBytes])
}
