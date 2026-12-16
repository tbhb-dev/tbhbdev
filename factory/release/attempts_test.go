// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package release_test

import (
	"os"
	"slices"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/release"
)

func openWithIntent(t *testing.T) (release.Store, string, string) {
	t.Helper()

	dir := t.TempDir()

	store, err := release.OpenStore(dir)
	if err != nil {
		t.Fatalf("OpenStore() error = %v", err)
	}

	cut := sampleCut()

	_, err = store.RecordIntent(cut)
	if err != nil {
		t.Fatalf("RecordIntent() error = %v", err)
	}

	return store, dir, cut.CutID
}

const reasonBadDigest = "bad digest"

func sampleAttempt(stage, cause, outcome string, when time.Time) release.Attempt {
	return release.Attempt{
		Time:      when,
		Stage:     stage,
		EffectKey: stage + "/" + kindImage,
		Cause:     cause,
		Outcome:   outcome,
		Ordinal:   0,
	}
}

func TestAttemptsKeepOrdinalOnReplayAndAdvanceOnRerun(t *testing.T) {
	t.Parallel()

	store, _, cutID := openWithIntent(t)
	start := time.Date(2026, 12, 13, 19, 0, 0, 0, time.UTC)

	_, err := store.RecordAttempt("missing", sampleAttempt("signing", "initial", "failed", start))
	checkErr(t, err, release.ErrIntentMissing)

	first, err := store.RecordAttempt(cutID, sampleAttempt("signing", "initial", "failed", start))
	if err != nil || first.Ordinal != 1 {
		t.Fatalf("first attempt = %+v, err = %v", first, err)
	}

	replay, err := store.RecordAttempt(cutID, sampleAttempt("signing", "initial", "failed", start.Add(time.Hour)))
	if err != nil || replay.Ordinal != 1 || !replay.Time.Equal(start) {
		t.Fatalf("replay = %+v, err = %v; want ordinal 1 at %v", replay, err, start)
	}

	rerun, err := store.RecordAttempt(cutID, sampleAttempt("signing", "rerun", "succeeded", start.Add(time.Hour)))
	if err != nil || rerun.Ordinal != 2 {
		t.Fatalf("rerun = %+v, err = %v", rerun, err)
	}

	other, err := store.RecordAttempt(cutID, sampleAttempt("publish", "initial", "succeeded", start))
	if err != nil || other.Ordinal != 1 {
		t.Fatalf("publish attempt = %+v, err = %v", other, err)
	}

	loaded, err := store.Load(cutID)
	if err != nil || !slices.Equal(loaded.Attempts, []release.Attempt{first, rerun, other}) {
		t.Fatalf("Load() attempts = %+v, err = %v", loaded.Attempts, err)
	}

	for _, invalid := range []release.Attempt{
		sampleAttempt("deploy", "initial", "failed", start),
		sampleAttempt("tag", "", "failed", start),
		sampleAttempt("notes", "initial", "", start),
		sampleAttempt("verification", "initial", "failed", time.Time{}),
		{Stage: "tag", EffectKey: "", Cause: "initial", Outcome: "failed", Time: start, Ordinal: 0},
	} {
		_, invErr := store.RecordAttempt(cutID, invalid)
		checkErr(t, invErr, release.ErrInvalidInput)
	}
}

func checkRepair(t *testing.T, rec release.Record, defect, repair string) {
	t.Helper()

	if len(rec.Repairs) != 1 || rec.Repairs[0].Defect != defect || rec.Repairs[0].Repair != repair {
		t.Fatalf("Repairs = %+v", rec.Repairs)
	}
}

func TestRecordPersistsReleaseTimeReceiptsWithdrawalsDecisionsAndRepairs(t *testing.T) {
	t.Parallel()

	store, dir, cutID := openWithIntent(t)
	stamp := time.Date(2026, 12, 13, 20, 0, 0, 0, time.FixedZone("EST", -5*3600))
	withdrawal := release.Withdrawal{Kind: kindImage, Reason: reasonBadDigest, Time: stamp}
	decision := release.Decision{Defect: "defect-7", Verdict: "accepted", Time: stamp}

	const defect, repair = "defect-7", "cut-2026-12-14-01"

	for range 2 {
		for _, err := range []error{
			store.SetReleaseTime(cutID, stamp),
			store.ClaimReceipt(cutID, "receipt-1"),
			store.Withdraw(cutID, withdrawal),
			store.DecideDefect(cutID, decision),
			store.LinkRepair(cutID, defect, repair),
		} {
			if err != nil {
				t.Fatalf("record error = %v", err)
			}
		}
	}

	reopened, err := release.OpenStore(dir)
	if err != nil {
		t.Fatalf("reopen error = %v", err)
	}

	rec, err := reopened.Load(cutID)
	if err != nil {
		t.Fatalf("Load() error = %v", err)
	}

	if rec.ReleaseTime == nil || !rec.ReleaseTime.Equal(stamp) || len(rec.Receipts) != 1 || len(rec.Withdrawals) != 1 ||
		len(rec.Decisions) != 1 || rec.Withdrawals[0].Kind != kindImage || rec.Cut.Route != sampleCut().Route {
		t.Fatalf("Load() = %+v", rec)
	}

	checkRepair(t, rec, defect, repair)

	checkErr(t, store.SetReleaseTime(cutID, stamp.Add(time.Minute)), release.ErrImmutableCut)
	checkErr(t, store.ClaimReceipt(cutID, " "), release.ErrInvalidInput)
	checkErr(
		t,
		store.Withdraw(cutID, release.Withdrawal{Kind: kindImage, Reason: "", Time: stamp}),
		release.ErrInvalidInput,
	)
	checkErr(t, store.LinkRepair("missing", defect, repair), release.ErrIntentMissing)
	checkErr(t, store.SetReleaseTime(cutID, time.Time{}), release.ErrInvalidInput)
	checkErr(
		t,
		store.DecideDefect(cutID, release.Decision{Defect: " ", Verdict: "accepted", Time: stamp}),
		release.ErrInvalidInput,
	)
	checkErr(t, store.LinkRepair(cutID, defect, " "), release.ErrInvalidInput)
}

func TestRecordAttemptReturnsZeroOnSaveError(t *testing.T) {
	t.Parallel()

	store, dir, cutID := openWithIntent(t)
	start := time.Date(2026, 12, 13, 19, 0, 0, 0, time.UTC)

	info, statErr := os.Stat(dir)
	if statErr != nil || info == nil {
		t.Fatalf("Stat() = %v, error = %v", info, statErr)

		return
	}

	origMode := info.Mode().Perm()

	err := os.Chmod(dir, origMode&^0o200)
	if err != nil {
		t.Fatalf("Chmod() error = %v", err)
	}

	t.Cleanup(func() {
		chmodErr := os.Chmod(dir, origMode)
		if chmodErr != nil {
			t.Errorf("restore Chmod() error = %v", chmodErr)
		}
	})

	got, recErr := store.RecordAttempt(cutID, sampleAttempt("signing", "initial", "succeeded", start))
	if recErr == nil {
		t.Fatalf("RecordAttempt() = %+v, want save error", got)
	}

	var wantZero release.Attempt
	if got != wantZero {
		t.Fatalf("RecordAttempt() on save error = %+v, want zero Attempt", got)
	}
}

func recordAttemptWant(
	t *testing.T, store release.Store, cutID string, attempt release.Attempt, wantOrdinal int, wantTime time.Time,
) {
	t.Helper()

	got, err := store.RecordAttempt(cutID, attempt)
	if err != nil || got.Ordinal != wantOrdinal || !got.Time.Equal(wantTime) || got.Time.Location() != time.UTC {
		t.Fatalf("RecordAttempt(%s, %s) = %+v, err = %v; want ordinal %d at %v",
			attempt.Stage, attempt.EffectKey, got, err, wantOrdinal, wantTime)
	}
}

func checkAttemptCount(t *testing.T, store release.Store, cutID string, want int) {
	t.Helper()

	loaded, err := store.Load(cutID)
	if err != nil || len(loaded.Attempts) != want {
		t.Fatalf("Load(%s) attempts = %d, err = %v; want %d", cutID, len(loaded.Attempts), err, want)
	}
}

func TestAllStagesRecordIndependentOrdinalsAndKeepOrdinalOnLookup(t *testing.T) {
	t.Parallel()

	const (
		estOffsetSeconds = -5 * 3600
		extraTagAttempts = 2
		rerunOrdinal     = 2
		replayDelayFirst = 2 * time.Hour
		replayDelayRerun = 3 * time.Hour
		stageTag         = "tag"
		causeInitial     = "initial"
		causeRerun       = "rerun"
		outcomeSucceeded = "succeeded"
	)

	store, dir, cutID := openWithIntent(t)
	start := time.Date(2026, 12, 13, 19, 0, 0, 0, time.FixedZone("EST", estOffsetSeconds))
	stages := []string{"signing", stageTag, "notes", "verification", "publish"}

	for _, stage := range stages {
		recordAttemptWant(t, store, cutID, sampleAttempt(stage, causeInitial, outcomeSucceeded, start), 1, start)
	}

	tagBinary := release.Attempt{
		Time: start, Stage: stageTag, EffectKey: "tag/binary",
		Cause: causeInitial, Outcome: outcomeSucceeded, Ordinal: 0,
	}
	recordAttemptWant(t, store, cutID, tagBinary, 1, start)

	rerunAt := start.Add(time.Hour)
	rerunAttempt := sampleAttempt(stageTag, causeRerun, outcomeSucceeded, rerunAt)
	recordAttemptWant(t, store, cutID, rerunAttempt, rerunOrdinal, rerunAt)

	wantCount := len(stages) + extraTagAttempts
	checkAttemptCount(t, store, cutID, wantCount)

	reopened, openErr := release.OpenStore(dir)
	if openErr != nil {
		t.Fatalf("OpenStore() error = %v", openErr)
	}

	checkAttemptCount(t, reopened, cutID, wantCount)

	firstReplay := sampleAttempt(stageTag, causeInitial, outcomeSucceeded, start.Add(replayDelayFirst).UTC())
	recordAttemptWant(t, store, cutID, firstReplay, 1, start)

	secondReplay := sampleAttempt(stageTag, causeRerun, outcomeSucceeded, start.Add(replayDelayRerun))
	recordAttemptWant(t, store, cutID, secondReplay, rerunOrdinal, rerunAt)

	checkAttemptCount(t, store, cutID, wantCount)
}

func TestWithdrawalNamesCutKindAndKeepsEachReason(t *testing.T) {
	t.Parallel()

	store, _, cutID := openWithIntent(t)
	stamp := time.Date(2026, 12, 13, 21, 0, 0, 0, time.UTC)
	first := release.Withdrawal{Kind: kindImage, Reason: reasonBadDigest, Time: stamp}

	checkErr(t, store.Withdraw(cutID, release.Withdrawal{Kind: "docs", Reason: reasonBadDigest, Time: stamp}),
		release.ErrInvalidInput)

	for range 2 {
		err := store.Withdraw(cutID, first)
		if err != nil {
			t.Fatalf("Withdraw() error = %v", err)
		}
	}

	err := store.Withdraw(cutID, release.Withdrawal{Kind: kindImage, Reason: "signer revoked", Time: stamp})
	if err != nil {
		t.Fatalf("Withdraw() second reason error = %v", err)
	}

	rec, err := store.Load(cutID)
	if err != nil || len(rec.Withdrawals) != 2 || rec.Withdrawals[0] != first {
		t.Fatalf("Load() withdrawals = %+v, err = %v", rec.Withdrawals, err)
	}
}
