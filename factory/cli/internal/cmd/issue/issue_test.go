// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package issue_test

import (
	"bytes"
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/contenttest"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/issue"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

// world is the live issue, the courier, and the checks. It records what the courier received.
type world struct {
	contenttest.Pass

	sent    []string
	audit   bytes.Buffer
	version int64
	leak    bool
}

func (w *world) Target(context.Context, ref.Ref) (write.Target, error) {
	return write.Target{
		Current: doc.Parse([]byte{}, doc.Markdown), Version: w.version, Snapshot: [32]byte{1},
		Visibility: ref.Public, Exists: w.version != 0,
	}, nil
}

func (w *world) Scan(_ context.Context, text []byte, _ ref.Visibility) ([]write.Finding, error) {
	if w.leak && strings.Contains(string(text), "ghp_") {
		return []write.Finding{{Rule: "github-pat", Line: 3}}, nil
	}

	return nil, nil
}

func (w *world) Write(_ context.Context, sealed write.Sealed, _ write.ApplyOptions) (int, error) {
	w.sent = append(w.sent, string(sealed.Body()))

	return 42, nil
}

func run(t *testing.T, w *world, stdin string, args ...string) (string, error) {
	t.Helper()

	registry, err := kind.NewRegistry()
	if err != nil {
		t.Fatalf("NewRegistry() error = %v", err)
	}

	var out bytes.Buffer

	deps := issue.Deps{
		Writer: write.Writer{
			Kinds: &registry, Transport: w, Schema: w, Linter: w, Scanner: w,
			Attribute: attribute.Ports{Identity: w, Trailers: w},
		},
		Courier: w,
		Audit:   write.LineSink{Out: &w.audit, Now: time.Now},
		Stdin:   strings.NewReader(stdin),
		Stdout:  &out,
	}

	err = issue.Run(t.Context(), deps, args)

	return out.String(), err
}

func fixture(t *testing.T, name string) string {
	t.Helper()

	data, err := os.ReadFile(filepath.Join("testdata", name))
	if err != nil {
		t.Fatal(err)
	}

	return string(data)
}

// TestGolden checks that the body the courier receives is the golden fixture, byte for byte, and
// that a dry run prints the same bytes without sending them.
func TestGolden(t *testing.T) {
	t.Parallel()

	for _, tc := range []struct {
		name   string
		args   []string
		stdout string
	}{
		{"create", []string{"create", "--repo", "o/r"}, "o/r#42\n"},
		{"edit", []string{"edit", "--repo", "o/r", "--number", "7", "--if-version", "3"}, "o/r#42\n"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			want := fixture(t, tc.name+".golden.md")
			w := &world{version: 3}

			stdout, err := run(t, w, fixture(t, tc.name+".draft.md"), tc.args...)
			if err != nil || stdout != tc.stdout || len(w.sent) != 1 || w.sent[0] != want {
				t.Errorf("run() = %q, %v, sent %q, want %q and body %q", stdout, err, w.sent, tc.stdout, want)
			}

			if !strings.Contains(w.audit.String(), `"verb":"`) {
				t.Errorf("audit = %q, want one line", w.audit.String())
			}

			dry := &world{version: 3}

			stdout, err = run(t, dry, fixture(t, tc.name+".draft.md"), append(tc.args, "--dry-run")...)
			if err != nil || stdout != want || len(dry.sent) != 0 {
				t.Errorf("dry run = %q, %v, sent %d, want %q and nothing sent", stdout, err, len(dry.sent), want)
			}
		})
	}
}

// TestExitClasses checks that a stale target and a secret in the body carry the codes the command
// line maps to the stale and refused exit classes, and that nothing is sent.
func TestExitClasses(t *testing.T) {
	t.Parallel()

	secret := "# Title\n\nthe key is ghp_" + strings.Repeat("a", 36) + "\n"

	for _, tc := range []struct {
		name  string
		world *world
		stdin string
		args  []string
		code  string
	}{
		{"stale", &world{version: 5}, "# T\n\nb\n",
			[]string{"edit", "--repo", "o/r", "--number", "7", "--if-version", "3"}, contentports.CodeStale},
		{"secret", &world{leak: true}, secret, []string{"create", "--repo", "o/r"}, contentports.CodeSecret},
	} {
		t.Run(tc.name, func(t *testing.T) {
			t.Parallel()

			_, err := run(t, tc.world, tc.stdin, tc.args...)

			failure, ok := errors.AsType[*contentports.Error](err)
			if !ok || failure.Code != tc.code || len(tc.world.sent) != 0 {
				t.Errorf("run() error = %v, sent %d, want code %s and nothing sent", err, len(tc.world.sent), tc.code)
			}
		})
	}
}

func TestBadFlags(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{
		{"create", "--repo", "nope"},
		{"edit", "--repo", "o/r", "--number", "7", "--if-snapshot", "zz"},
	} {
		_, err := run(t, &world{}, "# T\n", args...)
		if !errors.Is(err, issue.ErrRepo) && !errors.Is(err, issue.ErrSnapshot) {
			t.Errorf("run(%v) error = %v, want a flag refusal", args, err)
		}
	}
}
