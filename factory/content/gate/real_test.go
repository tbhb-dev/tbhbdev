// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package gate_test

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/gate"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

// seeded is a token that gitleaks' github-pat rule matches. The pieces keep the
// source from matching the repository's own scan.
const seeded = "token = ghp_" + "aB3dE5gH7jK9" + "mN1pQ3sT5vW7" + "yZ9bC1dE3fG5\n"

// tool finds the pinned binary that Bazel put in the runfiles under env.
func tool(t *testing.T, env string) string {
	t.Helper()

	path := os.Getenv(env)
	if path == "" {
		t.Fatalf("%s is not set", env)
	}

	return filepath.Join(os.Getenv("TEST_SRCDIR"), path)
}

func TestRealVale(t *testing.T) {
	t.Parallel()

	root, err := filepath.Abs("testdata")
	if err != nil {
		t.Fatal(err)
	}

	profile := kind.LintProfile{ValePath: valeConfig, ValeSection: "draft/body.md", CSpell: false, Rumdl: false}
	linter := gate.Vale{Runner: execRunner{}, Exe: tool(t, "VALE"), Root: root}

	got, err := linter.Lint(t.Context(), profile, []byte("fine\n\nthis is forbidden\n"))
	if err != nil || len(got) != 1 || got[0].Rule != "T.Bad" || got[0].Line != 3 {
		t.Errorf("Lint() = %v, %v, want T.Bad on line 3", got, err)
	}

	exempt := kind.LintProfile{ValePath: valeConfig, ValeSection: "exact/draft.md", CSpell: false, Rumdl: false}

	for _, quiet := range []kind.LintProfile{noLint(), exempt} {
		got, err = linter.Lint(t.Context(), quiet, []byte("forbidden\n"))
		if err != nil || len(got) != 0 {
			t.Errorf("Lint(%+v) = %v, %v, want nothing", quiet, got, err)
		}
	}
}

func TestRealCog(t *testing.T) {
	t.Parallel()

	linter := gate.Cog{Runner: execRunner{}, Exe: tool(t, "COG")}

	for text, want := range map[string]int{"feat(x): add it": 0, "not conventional": 1} {
		got, err := linter.Lint(t.Context(), noLint(), []byte(text))
		if err != nil || len(got) != want {
			t.Errorf("Lint(%q) = %v, %v, want %d findings", text, got, err, want)
		}
	}
}

// world is the writer's transport, schema, and attribution ports, all empty.
type world struct{}

func (world) Target(context.Context, ref.Ref) (write.Target, error) {
	return write.Target{Current: nil, Version: 0, Snapshot: [32]byte{}, Visibility: ref.Public, Exists: false}, nil
}

func (world) Write(context.Context, write.Sealed, write.ApplyOptions) error { return nil }

func (world) Check(context.Context, kind.Kind, *doc.Document) error { return nil }

func (world) Posting(context.Context) (attribute.Trailer, bool, error) {
	return attribute.Trailer{Key: "", Value: ""}, false, nil
}

func (world) Live(context.Context) ([]attribute.Trailer, error) { return nil, nil }

func TestRealGitleaksThroughWriter(t *testing.T) {
	t.Parallel()

	var registry kind.Registry

	err := registry.Register(kind.Kind{
		Name: "issue", Schema: nil, Lint: noLint(), Validate: func(kind.Subject) []kind.Finding { return nil },
	})
	if err != nil {
		t.Fatal(err)
	}

	scanner := gate.Gitleaks{Runner: execRunner{}, Exe: tool(t, "GITLEAKS"), Config: "", Root: t.TempDir()}
	writer := write.Writer{
		Kinds: &registry, Transport: world{}, Schema: world{}, Scanner: scanner,
		Linter:    gate.Vale{Runner: execRunner{}, Exe: "", Root: ""},
		Attribute: attribute.Ports{Identity: world{}, Trailers: world{}}, Audit: nil,
	}
	target := ref.Ref{Kind: "issue", Repo: ref.Repo{Owner: "o", Name: "r"}, ID: "", Commit: "", Path: "", Number: 1}

	for _, test := range []struct{ body, code string }{{seeded, write.CodeSecret}, {"nothing\n", ""}} {
		patch := edit.Patch{Title: nil, Body: &test.body, Record: nil, Meta: nil, Sections: nil}

		_, applyErr := writer.Apply(
			t.Context(),
			target,
			patch,
			write.ApplyOptions{Expect: write.Expect{Version: nil, Digest: [32]byte{}}, LockHeld: false, DryRun: false},
		)

		refused, isRefusal := errors.AsType[*write.Error](applyErr)
		if test.code == "" && applyErr != nil || test.code != "" && (!isRefusal || refused.Code != test.code) {
			t.Errorf("Apply(%q) error = %v, want code %q", test.body, applyErr, test.code)
		}
	}
}
