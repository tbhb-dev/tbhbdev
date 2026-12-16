// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package release persists immutable release cut intents and logical stage
// attempts as versioned JSON records under atomic file locking and verifies published release kinds
// independently against destination state.
package release

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/files"
)

const (
	formatVersion              = 1
	recordFileMode os.FileMode = 0o600
	dirMode        os.FileMode = 0o700
	maxCutIDLen                = 128
)

var (
	// ErrInvalidInput reports a missing or malformed store directory or cut field.
	ErrInvalidInput = errors.New("invalid release input")
	// ErrIntentMissing reports a load on a cut with no recorded intent.
	ErrIntentMissing = errors.New("release cut intent not recorded")
	// ErrImmutableCut reports an attempt to alter an existing cut intent.
	ErrImmutableCut = errors.New("release cut intent is immutable")
	// ErrUnsupportedVersion reports a stored record with a newer format version.
	ErrUnsupportedVersion = errors.New("unsupported release record version")
)

// Cut is the immutable intent recorded before any release job starts.
type Cut struct {
	CutID     string    `json:"cutId"`
	Route     string    `json:"route"`
	GreenTime time.Time `json:"greenTime"`
	Kinds     []string  `json:"kinds"`
}

// Record holds the persisted cut intent and format version for one release cut.
type Record struct {
	Cut         Cut          `json:"cut"`
	ReleaseTime *time.Time   `json:"releaseTime,omitempty"`
	Attempts    []Attempt    `json:"attempts,omitempty"`
	Receipts    []string     `json:"receipts,omitempty"`
	Withdrawals []Withdrawal `json:"withdrawals,omitempty"`
	Decisions   []Decision   `json:"decisions,omitempty"`
	Repairs     []repairLink `json:"repairs,omitempty"`
	Version     int          `json:"version"`
}

// Store persists release cut records as atomic 0600 JSON files in a directory.
type Store struct {
	dir string
}

// OpenStore ensures dir exists and returns a Store backed by it.
func OpenStore(dir string) (Store, error) {
	if strings.TrimSpace(dir) == "" {
		return Store{dir: ""}, fmt.Errorf("%w: store directory required", ErrInvalidInput)
	}

	cleaned := filepath.Clean(dir)

	err := os.MkdirAll(cleaned, dirMode)
	if err != nil {
		return Store{dir: ""}, fmt.Errorf("create store dir: %w", err)
	}

	return Store{dir: cleaned}, nil
}

// Load reads the persisted Record for cutID.
func (store Store) Load(cutID string) (Record, error) {
	if !validCutID(cutID) {
		return Record{}, fmt.Errorf("%w: invalid cut id %q", ErrInvalidInput, cutID)
	}

	root, err := os.OpenRoot(store.dir)
	if err != nil {
		return Record{}, fmt.Errorf("open store dir: %w", err)
	}

	data, readErr := root.ReadFile(cutID + ".json")

	err = errors.Join(readErr, root.Close())
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return Record{}, fmt.Errorf("%w: %s", ErrIntentMissing, cutID)
		}

		return Record{}, fmt.Errorf("read record %s: %w", cutID, err)
	}

	var rec Record

	err = json.Unmarshal(data, &rec)
	if err != nil {
		return Record{}, fmt.Errorf("decode record %s: %w", cutID, err)
	}

	if rec.Version < 1 {
		return Record{}, fmt.Errorf("%w: record version %d", ErrInvalidInput, rec.Version)
	}

	if rec.Version > formatVersion {
		return Record{}, fmt.Errorf("%w: got %d, max %d", ErrUnsupportedVersion, rec.Version, formatVersion)
	}

	return rec, nil
}

// RecordIntent persists an immutable cut intent if absent, or verifies an identical replay.
func (store Store) RecordIntent(cut Cut) (Record, error) {
	if !validCutID(cut.CutID) || cut.GreenTime.IsZero() || blank(cut.Route) || len(cut.Kinds) == 0 ||
		blank(cut.Kinds...) || hasDuplicate(cut.Kinds) {
		return Record{}, fmt.Errorf("%w: invalid cut intent", ErrInvalidInput)
	}

	cut.GreenTime = cut.GreenTime.UTC().Round(0)
	cut.Kinds = slices.Clone(cut.Kinds)

	lock, err := files.Acquire(filepath.Join(store.dir, cut.CutID+".lock"))
	if err != nil {
		return Record{}, fmt.Errorf("acquire lock %s: %w", cut.CutID, err)
	}

	rec, writeErr := store.writeIntentLocked(cut)

	err = errors.Join(writeErr, lock.Release())
	if err != nil {
		return Record{}, err
	}

	return rec, nil
}

func (store Store) writeIntentLocked(cut Cut) (Record, error) {
	existing, err := store.Load(cut.CutID)
	if err == nil {
		if !cutsEqual(existing.Cut, cut) {
			return Record{}, fmt.Errorf("%w: %s", ErrImmutableCut, cut.CutID)
		}

		return existing, nil
	}

	if !errors.Is(err, ErrIntentMissing) {
		return Record{}, err
	}

	rec := Record{
		Cut:         cut,
		ReleaseTime: nil,
		Attempts:    nil,
		Receipts:    nil,
		Withdrawals: nil,
		Decisions:   nil,
		Repairs:     nil,
		Version:     formatVersion,
	}

	return rec, store.save(rec)
}

func (store Store) save(rec Record) error {
	encoded, err := json.MarshalIndent(rec, "", "  ")
	if err != nil {
		return fmt.Errorf("encode record %s: %w", rec.Cut.CutID, err)
	}

	err = files.WriteAtomic(filepath.Join(store.dir, rec.Cut.CutID+".json"), append(encoded, '\n'), recordFileMode)
	if err != nil {
		return fmt.Errorf("write record %s: %w", rec.Cut.CutID, err)
	}

	return nil
}

func validCutID(cutID string) bool {
	return cutID != "" && len(cutID) <= maxCutIDLen && cutID[0] != '.' &&
		strings.IndexFunc(cutID, func(ch rune) bool {
			return (ch < 'a' || ch > 'z') && (ch < 'A' || ch > 'Z') && (ch < '0' || ch > '9') &&
				ch != '-' && ch != '_' && ch != '.'
		}) == -1
}

func cutsEqual(first, second Cut) bool {
	return first.CutID == second.CutID &&
		first.Route == second.Route &&
		first.GreenTime.Equal(second.GreenTime) &&
		slices.Equal(first.Kinds, second.Kinds)
}

func hasDuplicate(values []string) bool {
	seen := make(map[string]struct{}, len(values))

	for _, value := range values {
		if _, ok := seen[value]; ok {
			return true
		}

		seen[value] = struct{}{}
	}

	return false
}
