// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package repo_test

import (
	"context"
	"errors"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/repo"
	"pgregory.net/rapid"
)

type fakeReader struct {
	err   error
	owner string
	name  string
}

func (f *fakeReader) Repository(_ context.Context, owner, name string) (repo.Info, error) {
	f.owner, f.name = owner, name

	return repo.Info{FullName: owner + "/" + name, DefaultBranch: "main"}, f.err
}

func TestParseName(t *testing.T) {
	t.Parallel()

	bad := []string{"", "x", "/x", "x/", "a/b/c", "-a/b", "a-/b", "a_b/c", "a/..", "a/.", "a/b c", "a/é",
		strings.Repeat("a", 40) + "/b", "a/" + strings.Repeat("b", 101)}
	for _, in := range bad {
		if _, _, err := repo.ParseName(in); !errors.Is(err, repo.ErrInvalidName) {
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

	rapid.Check(t, func(t *rapid.T) {
		owner := rapid.StringMatching(`[a-zA-Z0-9]([a-zA-Z0-9-]{0,37}[a-zA-Z0-9])?`).Draw(t, "owner")
		name := rapid.StringMatching(`[a-zA-Z0-9_-][a-zA-Z0-9._-]{0,98}`).Draw(t, "name")

		gotOwner, gotName, err := repo.ParseName(owner + "/" + name)
		if err != nil || gotOwner != owner || gotName != name {
			t.Fatalf("ParseName(%q/%q) = %q %q %v", owner, name, gotOwner, gotName, err)
		}
	})
}

func TestView(t *testing.T) {
	t.Parallel()

	reader := &fakeReader{}

	info, err := repo.View(t.Context(), reader, "o/n")
	if err != nil || info.FullName != "o/n" || reader.owner != "o" || reader.name != "n" {
		t.Fatalf("View = %+v, %v", info, err)
	}

	if _, err := repo.View(t.Context(), reader, "nope"); !errors.Is(err, repo.ErrInvalidName) {
		t.Fatalf("View bad name error = %v", err)
	}

	boom := errors.New("boom")
	if _, err := repo.View(t.Context(), &fakeReader{err: boom}, "o/n"); !errors.Is(err, boom) {
		t.Fatalf("View reader error = %v", err)
	}
}
