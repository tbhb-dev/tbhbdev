// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package repo_test

import (
	"context"
	"errors"
	"strings"
	"testing"

	"pgregory.net/rapid"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/repo"
)

var errBoom = errors.New("boom")

type fakeReader struct {
	err   error
	owner string
	name  string
}

func (f *fakeReader) Repository(_ context.Context, owner, name string) (repo.Info, error) {
	f.owner, f.name = owner, name

	return repo.Info{FullName: owner + "/" + name, DefaultBranch: "main", Private: false, Archived: false}, f.err
}

func TestParseName(t *testing.T) {
	t.Parallel()

	long := strings.Repeat("a", 40) + "/b"
	longName := "a/" + strings.Repeat("b", 101)
	bad := []string{
		"",
		"x",
		"/x",
		"x/",
		"a/b/c",
		"-a/b",
		"a-/b",
		"a_b/c",
		"a/..",
		"a/.",
		"a/b c",
		"a/é",
		long,
		longName,
	}

	for _, in := range bad {
		_, _, err := repo.ParseName(in)
		if !errors.Is(err, repo.ErrInvalidName) {
			t.Errorf("ParseName(%q) error = %v, want ErrInvalidName", in, err)
		}
	}

	owner, name, err := repo.ParseName("tbhb-dev/tbhbdev.x_y")
	if err != nil || owner != "tbhb-dev" || name != "tbhbdev.x_y" {
		t.Fatalf("ParseName = %q %q %v", owner, name, err)
	}
}

func FuzzParseName(f *testing.F) {
	for _, seed := range []string{"a/b", "", "/", "a/", "//", "-/-", "a/..", "ü/b", "a/b\x00"} {
		f.Add(seed)
	}

	f.Fuzz(func(t *testing.T, in string) {
		owner, name, err := repo.ParseName(in)
		if err == nil && owner+"/"+name != in {
			t.Fatalf("ParseName(%q) = %q, %q", in, owner, name)
		}
	})
}

func TestParseNameRoundTrip(t *testing.T) {
	t.Parallel()

	rapid.Check(t, func(draw *rapid.T) {
		owner := rapid.StringMatching(`[a-zA-Z0-9]([a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?`).Draw(draw, "owner")
		name := rapid.StringMatching(`[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,98}`).Draw(draw, "name")

		gotOwner, gotName, err := repo.ParseName(owner + "/" + name)
		if err != nil || gotOwner != owner || gotName != name {
			draw.Fatalf("ParseName(%q/%q) = %q %q %v", owner, name, gotOwner, gotName, err)
		}
	})
}

func TestView(t *testing.T) {
	t.Parallel()

	reader := new(fakeReader)

	info, err := repo.View(t.Context(), reader, "o/n")
	if err != nil || info.FullName != "o/n" || reader.owner != "o" || reader.name != "n" {
		t.Fatalf("View = %+v, %v", info, err)
	}

	_, err = repo.View(t.Context(), reader, "nope")
	if !errors.Is(err, repo.ErrInvalidName) {
		t.Fatalf("View bad name error = %v", err)
	}

	failing := new(fakeReader)
	failing.err = errBoom

	_, err = repo.View(t.Context(), failing, "o/n")
	if !errors.Is(err, errBoom) {
		t.Fatalf("View reader error = %v", err)
	}
}
