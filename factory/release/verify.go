// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package release

import (
	"cmp"
	"context"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strconv"
	"strings"
	"time"
)

// Kind identifies a published release artifact category.
type Kind string

// Kind values name supported release artifact categories.
const (
	KindImage    Kind = "image"
	KindBinary   Kind = "binary"
	KindModule   Kind = "module"
	KindStoreApp Kind = "store_app"
)

// Direction identifies which side of reconciliation detected a mismatch.
type Direction string

// Direction values distinguish missing or wrong claims from unclaimed destination writes.
const (
	DirectionReceiptToDestination Direction = "receipt_to_destination"
	DirectionDestinationToReceipt Direction = "destination_to_receipt"
)

// Field identifies which property mismatched during verification.
type Field string

// Field values name the verified properties reported in mismatches.
const (
	FieldDestination              Field = "destination"
	FieldVersion                  Field = "version"
	FieldTag                      Field = "tag"
	FieldAttestationSubjectDigest Field = "attestation_subject_digest"
	FieldTrustedSigner            Field = "trusted_signer"
	FieldModuleTag                Field = "module_tag"
	FieldProxyVersion             Field = "proxy_version"
	FieldModuleTagProxy           Field = "module_tag_proxy"
	FieldStoreSubmission          Field = "store_submission"
	FieldStoreAvailability        Field = "store_availability"
)

// Key identifies one release item within a destination.
type Key struct {
	Target string `json:"target"`
	ID     string `json:"id"`
}

// StoreStatus records store submission and availability separately.
type StoreStatus struct {
	Submitted bool `json:"submitted"`
	Available bool `json:"available"`
}

// State holds the verifiable fields of one published release write.
type State struct {
	Version                  string      `json:"version"`
	Tag                      string      `json:"tag"`
	AttestationSubjectDigest string      `json:"attestationSubjectDigest"`
	TrustedSigner            string      `json:"trustedSigner"`
	ModuleTag                string      `json:"moduleTag,omitempty"`
	ProxyVersion             string      `json:"proxyVersion,omitempty"`
	Store                    StoreStatus `json:"store"`
}

// Receipt records what a release claims was published.
type Receipt struct {
	Kind  Kind  `json:"kind"`
	Key   Key   `json:"key"`
	State State `json:"state"`
}

// Destination inspects live published state for one release kind.
type Destination interface {
	Inventory(ctx context.Context) ([]Key, error)
	Fetch(ctx context.Context, key Key) (State, error)
}

// Mismatch records one dated verification discrepancy.
type Mismatch struct {
	DetectedAt time.Time `json:"detectedAt"`
	Kind       Kind      `json:"kind"`
	Key        Key       `json:"key"`
	Direction  Direction `json:"direction"`
	Field      Field     `json:"field"`
	Expected   string    `json:"expected"`
	Actual     string    `json:"actual"`
}

// VerifyRequest configures an independent verification run across selected kinds.
type VerifyRequest struct {
	Now      time.Time
	Kinds    []Kind
	Receipts []Receipt
	Prior    []Mismatch
}

// Report records findings for the requested release kinds, including partial runs.
type Report struct {
	CheckedAt  time.Time  `json:"checkedAt"`
	Kinds      []Kind     `json:"kinds"`
	Mismatches []Mismatch `json:"mismatches"`
}

// Verifier independently reconciles receipts against destination state.
type Verifier struct {
	destinations map[Kind]Destination
}

// NewVerifier constructs a Verifier backed by per-kind destinations.
func NewVerifier(destinations map[Kind]Destination) *Verifier {
	return &Verifier{destinations: maps.Clone(destinations)}
}

var (
	errEmptyKinds       = errors.New("at least one kind is required")
	errZeroTime         = errors.New("verification time is required")
	errUnknownKind      = errors.New("unknown destination kind")
	errDuplicateReceipt = errors.New("duplicate receipt key")
)

// Verify checks the requested kinds independently against their destinations.
// An incomplete check returns an error alongside any findings it could verify.
func (verifier *Verifier) Verify(ctx context.Context, req VerifyRequest) (Report, error) {
	if len(req.Kinds) == 0 {
		return Report{}, errEmptyKinds
	}

	if req.Now.IsZero() {
		return Report{}, errZeroTime
	}

	kinds := slices.Compact(slices.Sorted(slices.Values(req.Kinds)))
	now := req.Now.UTC()
	mismatches := append([]Mismatch{}, req.Prior...)

	var failures []error

	for idx := range mismatches {
		mismatches[idx].DetectedAt = mismatches[idx].DetectedAt.UTC()
	}

	for _, kind := range kinds {
		dest := verifier.destinations[kind]
		if dest == nil {
			failures = append(failures, fmt.Errorf("%w: %s", errUnknownKind, kind))

			continue
		}

		found, err := verifyKind(ctx, dest, kind, req.Receipts, now)
		for _, mismatch := range found {
			if !hasPrior(req.Prior, mismatch) {
				mismatches = append(mismatches, mismatch)
			}
		}

		if err != nil {
			failures = append(failures, err)
		}
	}

	return Report{CheckedAt: now, Kinds: kinds, Mismatches: mismatches}, errors.Join(failures...)
}

func verifyKind(
	ctx context.Context, dest Destination, kind Kind, allReceipts []Receipt, now time.Time,
) ([]Mismatch, error) {
	receipts := make(map[Key]Receipt)

	for _, rec := range allReceipts {
		if rec.Kind != kind {
			continue
		}

		if _, exists := receipts[rec.Key]; exists {
			return nil, fmt.Errorf("%w: %s %s/%s", errDuplicateReceipt, kind, rec.Key.Target, rec.Key.ID)
		}

		receipts[rec.Key] = rec
	}

	invKeys, invErr := dest.Inventory(ctx)
	if invErr != nil {
		return nil, fmt.Errorf("inventory %s: %w", kind, invErr)
	}

	invKeys = slices.Compact(slices.SortedFunc(slices.Values(invKeys), compareKey))

	var (
		mismatches []Mismatch
		failures   []error
	)

	addDestMismatch := func(key Key, dir Direction, expected, actual string) {
		mismatches = append(mismatches, Mismatch{
			DetectedAt: now, Kind: kind, Key: key, Direction: dir,
			Field: FieldDestination, Expected: expected, Actual: actual,
		})
	}

	for _, key := range slices.SortedFunc(maps.Keys(receipts), compareKey) {
		if _, ok := slices.BinarySearchFunc(invKeys, key, compareKey); !ok {
			addDestMismatch(key, DirectionReceiptToDestination, "present", "missing")

			continue
		}

		obs, fetchErr := dest.Fetch(ctx, key)
		if fetchErr != nil {
			failures = append(failures, fmt.Errorf("fetch %s %s/%s: %w", kind, key.Target, key.ID, fetchErr))

			continue
		}

		mismatches = append(mismatches, compareState(receipts[key], obs, now)...)
	}

	for _, key := range invKeys {
		if _, ok := receipts[key]; !ok {
			addDestMismatch(key, DirectionDestinationToReceipt, "absent", "present")
		}
	}

	return mismatches, errors.Join(failures...)
}

// hasPrior reports whether prior already records mismatch, so the first detection date is kept.
func hasPrior(prior []Mismatch, mismatch Mismatch) bool {
	return slices.ContainsFunc(prior, func(old Mismatch) bool {
		old.DetectedAt = mismatch.DetectedAt

		return old == mismatch
	})
}

func compareKey(left, right Key) int {
	return cmp.Or(strings.Compare(left.Target, right.Target), strings.Compare(left.ID, right.ID))
}

func compareState(rec Receipt, obs State, now time.Time) []Mismatch {
	var mismatches []Mismatch

	diff := func(field Field, expected, actual string) {
		if expected != actual {
			mismatches = append(mismatches, Mismatch{
				DetectedAt: now, Kind: rec.Kind, Key: rec.Key, Direction: DirectionReceiptToDestination,
				Field: field, Expected: expected, Actual: actual,
			})
		}
	}

	diff(FieldVersion, rec.State.Version, obs.Version)
	diff(FieldTag, rec.State.Tag, obs.Tag)
	diff(FieldAttestationSubjectDigest, rec.State.AttestationSubjectDigest, obs.AttestationSubjectDigest)
	diff(FieldTrustedSigner, rec.State.TrustedSigner, obs.TrustedSigner)

	if rec.Kind == KindModule {
		diff(FieldModuleTag, rec.State.ModuleTag, obs.ModuleTag)
		diff(FieldProxyVersion, rec.State.ProxyVersion, obs.ProxyVersion)

		if obs.ModuleTag != "" || obs.ProxyVersion != "" {
			tagVer := obs.ModuleTag
			if _, cut, ok := strings.CutLast(tagVer, "/"); ok && cut != "" {
				tagVer = cut
			}

			diff(FieldModuleTagProxy, tagVer, obs.ProxyVersion)
		}
	}

	if rec.Kind == KindStoreApp {
		boolStr := strconv.FormatBool
		diff(FieldStoreSubmission, boolStr(rec.State.Store.Submitted), boolStr(obs.Store.Submitted))
		diff(FieldStoreAvailability, boolStr(rec.State.Store.Available), boolStr(obs.Store.Available))
	}

	return mismatches
}
