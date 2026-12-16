// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package release

import (
	"errors"
	"fmt"
	"path/filepath"
	"slices"
	"strings"
	"time"

	"go.tbhb.dev/tbhbdev/factory/support/files"
)

// validStage reports whether stage is a release stage that records logical attempts.
func validStage(stage string) bool {
	switch stage {
	case "signing", "tag", "notes", "verification", "publish":
		return true
	default:
		return false
	}
}

// Attempt is one logical attempt of a release stage. Ordinal counts the
// attempts for the same stage and effect key, starting at 1.
type Attempt struct {
	Time      time.Time `json:"time"`
	Stage     string    `json:"stage"`
	EffectKey string    `json:"effectKey"`
	Cause     string    `json:"cause"`
	Outcome   string    `json:"outcome"`
	Ordinal   int       `json:"ordinal"`
}

// Withdrawal records a kind withdrawn from a cut and why.
type Withdrawal struct {
	Time   time.Time `json:"time"`
	Kind   string    `json:"kind"`
	Reason string    `json:"reason"`
}

// Decision records the verdict reached on a defect reported outside the release.
type Decision struct {
	Time    time.Time `json:"time"`
	Defect  string    `json:"defect"`
	Verdict string    `json:"verdict"`
}

// repairLink links a defect to the cut or change that repairs it. It stays
// unexported to keep the package's exported surface within its ratchet;
// callers set it through LinkRepair and read it from Record.Repairs.
type repairLink struct {
	Defect string `json:"defect"`
	Repair string `json:"repair"`
}

// RecordAttempt appends a logical stage attempt, or returns the stored one when
// the stage, effect key, cause, and outcome repeat. A replay keeps its ordinal
// and original time; a different cause or outcome takes the next ordinal.
func (store Store) RecordAttempt(cutID string, attempt Attempt) (Attempt, error) {
	if !validStage(attempt.Stage) || blank(attempt.EffectKey, attempt.Cause, attempt.Outcome) ||
		attempt.Time.IsZero() {
		return Attempt{}, fmt.Errorf("%w: invalid attempt", ErrInvalidInput)
	}

	attempt.Time = normalize(attempt.Time)

	var stored Attempt

	err := store.update(cutID, func(rec *Record) (bool, error) {
		ordinal := 0

		for _, prior := range rec.Attempts {
			if prior.Stage != attempt.Stage || prior.EffectKey != attempt.EffectKey {
				continue
			}

			ordinal++

			if prior.Cause == attempt.Cause && prior.Outcome == attempt.Outcome {
				stored = prior

				return false, nil
			}
		}

		attempt.Ordinal = ordinal + 1
		stored = attempt
		rec.Attempts = append(rec.Attempts, attempt)

		return true, nil
	})
	if err != nil {
		return Attempt{}, err
	}

	return stored, nil
}

// SetReleaseTime records when the cut was released; an identical replay is a no-op.
func (store Store) SetReleaseTime(cutID string, when time.Time) error {
	if when.IsZero() {
		return fmt.Errorf("%w: release time required", ErrInvalidInput)
	}

	when = normalize(when)

	return store.update(cutID, func(rec *Record) (bool, error) {
		if rec.ReleaseTime == nil {
			rec.ReleaseTime = &when

			return true, nil
		}

		if !rec.ReleaseTime.Equal(when) {
			return false, fmt.Errorf("%w: release time of %s", ErrImmutableCut, cutID)
		}

		return false, nil
	})
}

// ClaimReceipt records a destination receipt claimed by the cut.
func (store Store) ClaimReceipt(cutID, receipt string) error {
	return addOnce(store, cutID, func(rec *Record) *[]string { return &rec.Receipts }, receipt, !blank(receipt))
}

// Withdraw records a kind of the cut withdrawn from it; a kind outside the cut is invalid.
func (store Store) Withdraw(cutID string, withdrawal Withdrawal) error {
	withdrawal.Time = normalize(withdrawal.Time)
	if blank(withdrawal.Kind, withdrawal.Reason) || withdrawal.Time.IsZero() {
		return fmt.Errorf("%w: invalid withdrawal", ErrInvalidInput)
	}

	return store.update(cutID, func(rec *Record) (bool, error) {
		if !slices.Contains(rec.Cut.Kinds, withdrawal.Kind) {
			return false, fmt.Errorf("%w: kind %q is not in cut %s", ErrInvalidInput, withdrawal.Kind, cutID)
		}

		if slices.Contains(rec.Withdrawals, withdrawal) {
			return false, nil
		}

		rec.Withdrawals = append(rec.Withdrawals, withdrawal)

		return true, nil
	})
}

// DecideDefect records the decision on a defect reported outside the release.
func (store Store) DecideDefect(cutID string, decision Decision) error {
	decision.Time = normalize(decision.Time)
	list := func(rec *Record) *[]Decision { return &rec.Decisions }

	return addOnce(store, cutID, list, decision, !blank(decision.Defect, decision.Verdict) && !decision.Time.IsZero())
}

// LinkRepair records the repair linked to a defect.
func (store Store) LinkRepair(cutID, defect, repair string) error {
	link := repairLink{Defect: defect, Repair: repair}

	return addOnce(store, cutID, func(rec *Record) *[]repairLink { return &rec.Repairs }, link, !blank(defect, repair))
}

// addOnce appends a valid item to a record list unless the list already holds it.
func addOnce[T comparable](store Store, cutID string, field func(*Record) *[]T, item T, valid bool) error {
	if !valid {
		return fmt.Errorf("%w: invalid %T", ErrInvalidInput, item)
	}

	return store.update(cutID, func(rec *Record) (bool, error) {
		items := field(rec)
		if slices.Contains(*items, item) {
			return false, nil
		}

		*items = append(*items, item)

		return true, nil
	})
}

// update loads the recorded cut under its lock, applies change, and saves the
// record when change reports a modification.
func (store Store) update(cutID string, change func(*Record) (bool, error)) error {
	if !validCutID(cutID) {
		return fmt.Errorf("%w: invalid cut id %q", ErrInvalidInput, cutID)
	}

	lock, err := files.Acquire(filepath.Join(store.dir, cutID+".lock"))
	if err != nil {
		return fmt.Errorf("acquire lock %s: %w", cutID, err)
	}

	return errors.Join(store.updateLocked(cutID, change), lock.Release())
}

func (store Store) updateLocked(cutID string, change func(*Record) (bool, error)) error {
	rec, err := store.Load(cutID)
	if err != nil {
		return err
	}

	changed, err := change(&rec)
	if err != nil || !changed {
		return err
	}

	return store.save(rec)
}

func blank(values ...string) bool {
	return slices.ContainsFunc(values, func(value string) bool { return strings.TrimSpace(value) == "" })
}

// normalize returns when as a UTC instant without a monotonic reading, so records compare and encode stably.
func normalize(when time.Time) time.Time {
	return when.UTC().Round(0)
}
