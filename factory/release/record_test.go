// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package release_test

import (
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/release"
)

const kindImage = "image"

func sampleCut() release.Cut {
	return release.Cut{
		CutID:     "cut-2026-12-13-01",
		Route:     "main/component-release",
		GreenTime: time.Date(2026, 12, 13, 18, 0, 0, 0, time.FixedZone("EST", -5*3600)),
		Kinds:     []string{kindImage, "binary"},
	}
}

func checkErr(t *testing.T, got, want error) {
	t.Helper()

	if !errors.Is(got, want) {
		t.Fatalf("err = %v, want %v", got, want)
	}
}

func checkCut(t *testing.T, got, want release.Cut) {
	t.Helper()

	if got.CutID != want.CutID || got.Route != want.Route || !got.GreenTime.Equal(want.GreenTime) ||
		!slices.Equal(got.Kinds, want.Kinds) {
		t.Fatalf("cut = %+v, want %+v", got, want)
	}
}

func TestCutIntentImmutableAndPersisted(t *testing.T) {
	t.Parallel()

	_, openErr := release.OpenStore("")
	checkErr(t, openErr, release.ErrInvalidInput)

	dir := t.TempDir()

	store, err := release.OpenStore(dir)
	if err != nil {
		t.Fatalf("OpenStore() error = %v", err)
	}

	cut := sampleCut()

	_, err = store.Load(cut.CutID)
	checkErr(t, err, release.ErrIntentMissing)

	rec, err := store.RecordIntent(cut)
	if err != nil {
		t.Fatalf("RecordIntent() error = %v", err)
	}

	if rec.Version != 1 || rec.Cut.GreenTime.Location() != time.UTC {
		t.Fatalf("RecordIntent() = %+v", rec)
	}

	info, err := os.Stat(filepath.Join(dir, cut.CutID+".json"))
	if err != nil || info == nil || info.Mode().Perm() != fs.FileMode(0o600) {
		t.Fatalf("Stat() info = %v, err = %v; want 0600", info, err)
	}

	reopened, err := release.OpenStore(dir)
	if err != nil {
		t.Fatalf("reopen OpenStore() error = %v", err)
	}

	loaded, err := reopened.Load(cut.CutID)
	if err != nil || loaded.Version != 1 {
		t.Fatalf("Load() = %+v, err = %v", loaded, err)
	}

	checkCut(t, loaded.Cut, cut)

	_, err = store.RecordIntent(cut)
	if err != nil {
		t.Fatalf("identical RecordIntent() error = %v", err)
	}
}

func TestCutIntentRejectsMutationsAndInvalidInputs(t *testing.T) {
	t.Parallel()

	store, err := release.OpenStore(t.TempDir())
	if err != nil {
		t.Fatalf("OpenStore() error = %v", err)
	}

	cut := sampleCut()

	_, err = store.RecordIntent(cut)
	if err != nil {
		t.Fatalf("RecordIntent() error = %v", err)
	}

	for _, mutated := range []release.Cut{
		{CutID: cut.CutID, Route: "other", GreenTime: cut.GreenTime, Kinds: cut.Kinds},
		{CutID: cut.CutID, Route: cut.Route, GreenTime: cut.GreenTime.Add(time.Minute), Kinds: cut.Kinds},
		{CutID: cut.CutID, Route: cut.Route, GreenTime: cut.GreenTime, Kinds: []string{kindImage}},
	} {
		_, mutErr := store.RecordIntent(mutated)
		checkErr(t, mutErr, release.ErrImmutableCut)
	}

	loaded, err := store.Load(cut.CutID)
	if err != nil || loaded.Cut.Route != cut.Route {
		t.Fatalf("Load() after mutation = %+v, err = %v", loaded, err)
	}

	for _, invalid := range []release.Cut{
		{CutID: "../bad", Route: "m", GreenTime: cut.GreenTime, Kinds: cut.Kinds},
		{CutID: cut.CutID, Route: "", GreenTime: cut.GreenTime, Kinds: cut.Kinds},
		{CutID: cut.CutID, Route: " \t ", GreenTime: cut.GreenTime, Kinds: cut.Kinds},
		{CutID: cut.CutID, Route: "m", GreenTime: cut.GreenTime, Kinds: nil},
		{CutID: cut.CutID, Route: "m", GreenTime: cut.GreenTime, Kinds: []string{kindImage, " "}},
		{CutID: cut.CutID, Route: "m", GreenTime: cut.GreenTime, Kinds: []string{kindImage, kindImage}},
		{CutID: cut.CutID, Route: "m", GreenTime: time.Time{}, Kinds: cut.Kinds},
	} {
		_, invErr := store.RecordIntent(invalid)
		checkErr(t, invErr, release.ErrInvalidInput)
	}
}

func TestLoadFormatVersionAndUnknownFields(t *testing.T) {
	t.Parallel()

	dir := t.TempDir()

	store, err := release.OpenStore(dir)
	if err != nil {
		t.Fatalf("OpenStore() error = %v", err)
	}

	v1 := `{"version":1,"extra":true,"cut":{"cutId":"v1","greenTime":"2026-12-13T23:00:00Z","route":"m","kinds":["k"]}}`

	err = os.WriteFile(filepath.Join(dir, "v1.json"), []byte(v1), 0o600)
	if err != nil {
		t.Fatalf("WriteFile() error = %v", err)
	}

	_, err = store.Load("v1")
	if err != nil {
		t.Fatalf("Load(v1) error = %v", err)
	}

	v99 := `{"version":99,"cut":{"cutId":"v99","greenTime":"2026-12-13T23:00:00Z","route":"m","kinds":["k"]}}`

	err = os.WriteFile(filepath.Join(dir, "v99.json"), []byte(v99), 0o600)
	if err != nil {
		t.Fatalf("WriteFile() error = %v", err)
	}

	_, futureErr := store.Load("v99")
	checkErr(t, futureErr, release.ErrUnsupportedVersion)

	if !strings.Contains(futureErr.Error(), "99") || !strings.Contains(futureErr.Error(), "1") {
		t.Errorf("Load(v99) err = %v", futureErr)
	}
}
