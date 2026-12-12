// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package pr_test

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
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/pr"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentports"
)

const (
	flagRepo   = "--repo"
	flagNumber = "--number"
	testRepo   = "o/r"
	cmdEdit    = "edit"
	cmdTitle   = "title"
	cmdCreate  = "create"
	newNumber  = 42
)

// world is the live pull request, the courier and the checks. It records what the courier received.
type world struct {
	contenttest.Pass

	current string
	opened  string
	head    string
	base    string
	sent    []string
	audit   bytes.Buffer
	leak    bool
	fresh   bool
}

func newWorld(current string, leak bool) *world {
	return &world{
		Pass: contenttest.Pass{}, current: current, sent: nil, audit: bytes.Buffer{}, opened: "", head: "", base: "",
		leak: leak, fresh: false,
	}
}

func (w *world) Target(context.Context, ref.Ref) (write.Target, error) {
	return write.Target{
		Current: doc.Parse([]byte(w.current), doc.Markdown), Version: 0, Snapshot: [32]byte{1},
		Visibility: ref.Public, Exists: !w.fresh,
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

	if w.fresh {
		return newNumber, nil
	}

	return 0, nil
}

func fixture(t *testing.T, name string) string {
	t.Helper()

	data, err := os.ReadFile(filepath.Clean(filepath.Join("testdata", name)))
	if err != nil {
		t.Fatal(err)
	}

	return string(data)
}

func run(t *testing.T, live *world, stdin string, args ...string) (string, error) {
	t.Helper()

	var out bytes.Buffer

	deps := pr.Deps{
		Writer: write.Writer{
			Kinds: nil, Transport: live, Schema: live, Linter: live, Scanner: live,
			Attribute: attribute.Ports{Identity: live, Trailers: live},
		},
		Courier: live,
		Open: func(head, base string) write.Courier {
			live.head, live.base = head, base

			return live
		},
		OpenedBy:         live.opened,
		Audit:            write.LineSink{Out: &live.audit, Now: time.Now},
		Stdin:            strings.NewReader(stdin),
		Stdout:           &out,
		PullRequest:      nil,
		OpenPullRequests: nil,
	}

	err := pr.Run(t.Context(), deps, args)

	return out.String(), err
}

// TestGolden checks that the body the courier receives is the golden fixture, byte for byte, and
// that a dry run prints that body and sends nothing.
func TestGolden(t *testing.T) {
	t.Parallel()

	for _, row := range []struct {
		name, live, stdin string
		args              []string
	}{
		{cmdEdit, "# old\n\nbody\n", cmdEdit + ".draft.md", []string{cmdEdit, flagRepo, testRepo, flagNumber, "7"}},
		{
			cmdTitle, title(t), "",
			[]string{cmdTitle, flagRepo, testRepo, flagNumber, "7", "--title", "feat: new title"},
		},
	} {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()

			want := fixture(t, row.name+".golden.md")
			live := newWorld(row.live, false)

			stdin := ""
			if row.stdin != "" {
				stdin = fixture(t, row.stdin)
			}

			stdout, err := run(t, live, stdin, row.args...)
			if err != nil || len(live.sent) != 1 || live.sent[0] != want || !strings.Contains(stdout, "7") {
				t.Errorf("run() = %q, %v, sent %q, want body %q", stdout, err, live.sent, want)
			}

			if !strings.Contains(live.audit.String(), `"verb":"update"`) {
				t.Errorf("audit = %q, want one update line", live.audit.String())
			}

			dryRun(t, newWorld(live.current, false), stdin, want, row.args)
		})
	}
}

// TestCreate checks that a new pull request opens with the body of the golden fixture: the draft and
// then the Opened-by line, and that the courier gets the branches and the dry run sends nothing.
func TestCreate(t *testing.T) {
	t.Parallel()

	args := []string{cmdCreate, flagRepo, testRepo, "--head", "topic", "--base", "stack"}
	want := fixture(t, "create.golden.md")

	live := newWorld("", false)
	live.fresh, live.opened = true, "LLM model=anthropic:claude-sonnet-5-5;session=sha-256-64:abc"

	stdout, err := run(t, live, fixture(t, "create.draft.md"), args...)
	if err != nil || len(live.sent) != 1 || live.sent[0] != want || stdout != "o/r#42\n" {
		t.Errorf("run() = %q, %v, sent %q, want body %q", stdout, err, live.sent, want)
	}

	if live.head != "topic" || live.base != "stack" || !strings.Contains(live.audit.String(), `"verb":"create"`) {
		t.Errorf(
			"head %q, base %q, audit %q, want topic, stack and one create line",
			live.head, live.base, live.audit.String(),
		)
	}

	dry := newWorld("", false)
	dry.fresh, dry.opened = true, live.opened

	dryRun(t, dry, fixture(t, "create.draft.md"), want, args)
}

// dryRun checks that a dry run prints want and sends nothing.
func dryRun(t *testing.T, live *world, stdin, want string, args []string) {
	t.Helper()

	stdout, err := run(t, live, stdin, append(args, "--dry-run")...)
	if err != nil || stdout != want || len(live.sent) != 0 {
		t.Errorf("dry run = %q, %v, sent %d, want %q and nothing sent", stdout, err, len(live.sent), want)
	}
}

func title(t *testing.T) string {
	t.Helper()

	return fixture(t, "title.live.md")
}

// TestRefusals checks that a refused write carries the code the command line maps to an exit class
// and sends nothing.
func TestRefusals(t *testing.T) {
	t.Parallel()

	secret := "# Title\n\nthe key is ghp_" + strings.Repeat("a", 36) + "\n"

	for _, row := range []struct {
		name, current, stdin, code string
		args                       []string
	}{
		{
			"secret", "# old\n", secret, contentports.CodeSecret,
			[]string{cmdEdit, flagRepo, testRepo, flagNumber, "7"},
		},
	} {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()

			live := newWorld(row.current, true)

			_, err := run(t, live, row.stdin, row.args...)

			failure, ok := errors.AsType[*contentports.Error](err)
			if !ok || failure.Code != row.code || len(live.sent) != 0 {
				t.Errorf("run() error = %v, sent %d, want code %s and nothing sent", err, len(live.sent), row.code)
			}
		})
	}
}

func TestBadFlags(t *testing.T) {
	t.Parallel()

	for _, row := range []struct {
		want error
		args []string
	}{
		{pr.ErrRepo, []string{cmdEdit, flagRepo, "nope", flagNumber, "7"}},
		{pr.ErrNumber, []string{cmdEdit, flagRepo, testRepo}},
		{pr.ErrTitle, []string{cmdTitle, flagRepo, testRepo, flagNumber, "7"}},
		{pr.ErrBranch, []string{cmdCreate, flagRepo, testRepo}},
	} {
		_, err := run(t, newWorld("# T\n", false), "# T\n", row.args...)
		if !errors.Is(err, row.want) {
			t.Errorf("run(%v) error = %v, want %v", row.args, err, row.want)
		}
	}
}
