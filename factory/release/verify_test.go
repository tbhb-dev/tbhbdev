// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package release_test

import (
	"context"
	"encoding/json"
	"errors"
	"maps"
	"os"
	"slices"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/release"
)

var errBoom = errors.New("boom")

type fakeDest struct {
	invErr   error
	fetchErr error
	items    map[release.Key]release.State
	calls    int
}

func (fake *fakeDest) Inventory(_ context.Context) ([]release.Key, error) {
	fake.calls++
	if fake.invErr != nil {
		return nil, fake.invErr
	}

	return slices.Collect(maps.Keys(fake.items)), nil
}

func (fake *fakeDest) Fetch(_ context.Context, key release.Key) (release.State, error) {
	fake.calls++
	if fake.fetchErr != nil {
		return release.State{}, fake.fetchErr
	}

	return fake.items[key], nil
}

type scenario struct {
	Now      time.Time          `json:"now"`
	Name     string             `json:"name"`
	Kinds    []release.Kind     `json:"kinds"`
	Receipts []release.Receipt  `json:"receipts"`
	Items    []release.Receipt  `json:"items"`
	Prior    []release.Mismatch `json:"prior"`
	Want     []release.Mismatch `json:"want"`
	WantErr  bool               `json:"wantErr"`
}

func runScenario(t *testing.T, testCase scenario) {
	t.Helper()

	dests := make(map[release.Kind]release.Destination)

	for _, kind := range testCase.Kinds {
		items := make(map[release.Key]release.State)

		for _, item := range testCase.Items {
			if item.Kind == kind {
				items[item.Key] = item.State
			}
		}

		dests[kind] = &fakeDest{invErr: nil, fetchErr: nil, items: items, calls: 0}
	}

	report, err := release.NewVerifier(dests).Verify(t.Context(), release.VerifyRequest{
		Now: testCase.Now, Kinds: testCase.Kinds, Receipts: testCase.Receipts, Prior: testCase.Prior,
	})
	if (err != nil) != testCase.WantErr || (!testCase.WantErr && !slices.Equal(report.Mismatches, testCase.Want)) {
		t.Fatalf("Verify() = (%+v, %v), wantErr=%v want=%+v", report.Mismatches, err, testCase.WantErr, testCase.Want)
	}
}

func TestVerifyScenarios(t *testing.T) {
	t.Parallel()

	raw, err := os.ReadFile("testdata/cases.json")
	if err != nil {
		t.Fatalf("ReadFile() error = %v", err)
	}

	var scenarios []scenario

	unmarshalErr := json.Unmarshal(raw, &scenarios)
	if unmarshalErr != nil {
		t.Fatalf("Unmarshal() error = %v", unmarshalErr)
	}

	for _, testCase := range scenarios {
		t.Run(testCase.Name, func(t *testing.T) {
			t.Parallel()
			runScenario(t, testCase)
		})
	}
}

func TestVerifyChecksKindsIndependentlyAndErrors(t *testing.T) {
	t.Parallel()

	var state release.State

	imgKey, binKey := release.Key{Target: "img", ID: "1"}, release.Key{Target: "bin", ID: "1"}
	imgDest := &fakeDest{invErr: nil, fetchErr: nil, items: map[release.Key]release.State{imgKey: state}, calls: 0}
	binDest := &fakeDest{invErr: nil, fetchErr: nil, items: map[release.Key]release.State{binKey: state}, calls: 0}
	dests := make(map[release.Kind]release.Destination)
	dests[release.KindImage], dests[release.KindBinary] = imgDest, binDest
	verifier := release.NewVerifier(dests)
	binRec := release.Receipt{Kind: release.KindBinary, Key: binKey, State: state}
	req := release.VerifyRequest{
		Now: time.Date(2026, 12, 13, 18, 0, 0, 0, time.UTC), Kinds: []release.Kind{release.KindBinary},
		Receipts: []release.Receipt{{Kind: release.KindImage, Key: imgKey, State: state}, binRec}, Prior: nil,
	}

	report, err := verifier.Verify(t.Context(), req)
	if err != nil || len(report.Mismatches) != 0 || imgDest.calls != 0 || binDest.calls == 0 ||
		!slices.Equal(report.Kinds, []release.Kind{release.KindBinary}) {
		t.Fatalf("report=%+v err=%v imgCalls=%d binCalls=%d", report, err, imgDest.calls, binDest.calls)
	}

	req.Receipts = []release.Receipt{binRec}
	binDest.fetchErr = errBoom
	_, fetchErr := verifier.Verify(t.Context(), req)
	binDest.invErr = errBoom
	_, invErr := verifier.Verify(t.Context(), req)
	req.Kinds = []release.Kind{release.KindModule}
	_, unknownErr := verifier.Verify(t.Context(), req)

	if unknownErr == nil || fetchErr == nil || invErr == nil {
		t.Fatalf("expected errors for unknown/fetch/inv, got (%v, %v, %v)", unknownErr, fetchErr, invErr)
	}
}
