// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package issue_test

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"slices"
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
const (
	flagRepo      = "--repo"
	flagNumber    = "--number"
	cmdCreate     = "create"
	cmdEdit       = "edit"
	cmdComment    = "comment"
	createdNumber = 42
	testRepo      = "o/r"
	typeDecision  = "Decision"
	typeRequest   = "Request"
)

type world struct {
	contenttest.Pass

	sent    []string
	types   []string
	audit   bytes.Buffer
	version int64
	leak    bool
}

func newWorld(version int64, leak bool) *world {
	return &world{Pass: contenttest.Pass{}, sent: nil, types: nil, audit: bytes.Buffer{}, version: version, leak: leak}
}

func (w *world) Target(_ context.Context, target ref.Ref) (write.Target, error) {
	return write.Target{
		Current: doc.Parse([]byte{}, doc.Markdown), Version: w.version, Snapshot: [32]byte{1},
		Visibility: ref.Public, Exists: target.Number != 0,
	}, nil
}

func (w *world) Scan(_ context.Context, text []byte, _ ref.Visibility) ([]write.Finding, error) {
	if w.leak && strings.Contains(string(text), "ghp_") {
		return []write.Finding{{Rule: "github-pat", Line: 3}}, nil
	}

	return nil, nil
}

func (w *world) Write(_ context.Context, sealed write.Sealed, options write.ApplyOptions) (int, error) {
	w.sent = append(w.sent, string(sealed.Body()))
	w.types = append(w.types, options.IssueType)

	if number := sealed.Ref().Number; number != 0 {
		return number, nil
	}

	return createdNumber, nil
}

func run(t *testing.T, live *world, stdin string, args ...string) (string, error) {
	t.Helper()

	registry, err := kind.NewRegistry()
	if err != nil {
		t.Fatalf("NewRegistry() error = %v", err)
	}

	var out bytes.Buffer

	deps := issue.Deps{
		Writer: write.Writer{
			Kinds: &registry, Transport: live, Schema: live, Linter: live, Scanner: live,
			Attribute: attribute.Ports{Identity: live, Trailers: live},
		},
		Courier: live,
		Audit:   write.LineSink{Out: &live.audit, Now: time.Now},
		Stdin:   strings.NewReader(stdin),
		Stdout:  &out,
		Store:   nil,
	}

	err = issue.Run(t.Context(), deps, args)

	return out.String(), err
}

func fixture(t *testing.T, name string) string {
	t.Helper()

	data, err := os.ReadFile(filepath.Clean(filepath.Join("testdata", name)))
	if err != nil {
		t.Fatal(err)
	}

	return string(data)
}

// TestGolden checks the exact sealed bytes and the issue reference reported in the result and audit.
// A dry run prints the outgoing body and leaves the courier and audit untouched.
func TestGolden(t *testing.T) {
	t.Parallel()

	for _, row := range []struct {
		name   string
		kind   string
		verb   string
		args   []string
		number int
	}{
		{cmdCreate, "issue", "create", []string{cmdCreate, flagRepo, testRepo}, createdNumber},
		{cmdEdit, "issue", "update", []string{cmdEdit, flagRepo, testRepo, flagNumber, "7", "--if-version", "3"}, 7},
		{cmdComment, "issue-comment", "update", []string{cmdComment, flagRepo, testRepo, flagNumber, "7"}, 7},
	} {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()
			checkGolden(t, row.name, row.args, write.Entry{
				Time: time.Time{}, Verb: row.verb, Repo: testRepo, Kind: row.kind, Digest: "", Number: row.number,
			})
		})
	}
}

func checkGolden(t *testing.T, name string, args []string, wantAudit write.Entry) {
	t.Helper()

	ext := ".md"
	if name == cmdComment {
		ext = ".txt"
	}

	want := fixture(t, name+".golden"+ext)
	live := newWorld(3, false)
	wantStdout := fmt.Sprintf("%s#%d\n", wantAudit.Repo, wantAudit.Number)

	stdout, err := run(t, live, fixture(t, name+".draft"+ext), args...)
	if err != nil || stdout != wantStdout || len(live.sent) != 1 || live.sent[0] != want {
		t.Errorf("run() = %q, %v, sent %q, want %q and body %q", stdout, err, live.sent, wantStdout, want)
	}

	var entry write.Entry

	err = json.Unmarshal(live.audit.Bytes(), &entry)
	wantAudit.Time = entry.Time
	wantAudit.Digest = fmt.Sprintf("%x", sha256.Sum256([]byte(want)))

	if err != nil || entry != wantAudit {
		t.Errorf("audit = %q, want %+v", live.audit.String(), wantAudit)
	}

	dry := newWorld(3, false)

	stdout, err = run(t, dry, fixture(t, name+".draft"+ext), append(args, "--dry-run")...)
	wantBody := want

	if name != cmdComment {
		_, wantBody, _ = strings.Cut(want, "\n")
		wantBody = strings.TrimLeft(wantBody, "\r\n")
	}

	if err != nil || stdout != wantBody || len(dry.sent) != 0 {
		t.Errorf("dry run = %q, %v, sent %d, want %q and nothing sent", stdout, err, len(dry.sent), wantBody)
	}

	if dry.audit.Len() != 0 {
		t.Errorf("dry run audit = %q, want no entry", dry.audit.String())
	}
}

// TestExitClasses checks that a stale target and a secret in the body carry the codes the command
// line maps to the stale and refused exit classes, and that nothing is sent.
func TestExitClasses(t *testing.T) {
	t.Parallel()

	secret := "# Title\n\nthe key is ghp_" + strings.Repeat("a", 36) + "\n"
	commentArgs := []string{cmdComment, flagRepo, testRepo, flagNumber, "7"}

	for _, row := range []struct {
		name  string
		world *world
		stdin string
		code  string
		args  []string
	}{
		{
			"stale", newWorld(5, false), "# T\n\nb\n", contentports.CodeStale,
			[]string{cmdEdit, flagRepo, testRepo, flagNumber, "7", "--if-version", "3"},
		},
		{"secret", newWorld(0, true), secret, contentports.CodeSecret, []string{cmdCreate, flagRepo, testRepo}},
		{"comment secret", newWorld(3, true), secret, contentports.CodeSecret, commentArgs},
	} {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()

			_, err := run(t, row.world, row.stdin, row.args...)

			failure, ok := errors.AsType[*contentports.Error](err)
			if !ok || failure.Code != row.code || len(row.world.sent) != 0 {
				t.Errorf("run() error = %v, sent %d, want code %s and nothing sent", err, len(row.world.sent), row.code)
			}
		})
	}
}

func TestBadFlags(t *testing.T) {
	t.Parallel()

	for _, args := range [][]string{
		{cmdCreate, flagRepo, "nope"},
		{cmdEdit, flagRepo, testRepo, flagNumber, "7", "--if-snapshot", "zz"},
		{cmdEdit, flagRepo, testRepo},
		{cmdComment, flagRepo, testRepo},
	} {
		_, err := run(t, newWorld(0, false), "# T\n", args...)
		if !errors.Is(err, issue.ErrRepo) && !errors.Is(err, issue.ErrSnapshot) && !errors.Is(err, issue.ErrNumber) {
			t.Errorf("run(%v) error = %v, want a flag refusal", args, err)
		}
	}
}

func typedArgs(extra ...string) []string {
	return append([]string{cmdCreate, flagRepo, testRepo}, extra...)
}

const (
	flagType   = "--type"
	flagTitle  = "--title"
	flagOption = "--option"
	reasonText = "One cache serves every host."
)

func decisionFlags(reason string) []string {
	return []string{
		flagType, typeDecision, flagTitle, "Pick the cache for builds",
		"--outcome", "One cache is chosen for every build host.",
		"--verification", "A decision record names the cache.",
		flagOption, "Use the shared cache", flagOption, "Keep per-host caches",
		"--recommend", "Use the shared cache", "--reason", reason,
		"--undo", "Point the hosts back at their own caches.", "--checked", "o/r#9",
	}
}

// withoutFlags drops each named flag and its value.
func withoutFlags(args []string, names ...string) []string {
	var kept []string

	for i := 0; i < len(args); i++ {
		if slices.Contains(names, args[i]) {
			i++

			continue
		}

		kept = append(kept, args[i])
	}

	return kept
}

// TestTypedCreate checks that a Decision and a Request pass the write path's checks and reach the courier
// with their sections, and that nothing is read from standard input.
func TestTypedCreate(t *testing.T) {
	t.Parallel()

	for _, row := range []struct {
		name string
		kind string
		want []string
		args []string
	}{
		{
			"decision", typeDecision,
			[]string{
				"## Outcome\n\nOne cache is chosen for every build host.\n",
				"## Verification\n\n- V1: A decision record names the cache.\n",
				"## Options\n\n- Use the shared cache\n- Keep per-host caches\n",
				"## Recommendation\n\nUse the shared cache\n", "## Undo\n\nPoint", "## Decisions checked\n\n- o/r#9\n",
			},
			decisionFlags(reasonText),
		},
		{
			"decision without outcome or verification", typeDecision,
			[]string{
				"## Outcome\n\nMake this decision: Pick the cache for builds\n",
				"## Verification\n\n- V1: The chosen option is recorded on the issue and applied.\n",
			},
			withoutFlags(decisionFlags(reasonText), "--outcome", "--verification"),
		},
		{
			"request", typeRequest,
			[]string{"## Question\n\nMay the agent use it?\n"},
			[]string{flagType, typeRequest, flagTitle, "Ask about the account", "--question", "May the agent use it?"},
		},
	} {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()

			live := newWorld(0, false)

			stdout, err := run(t, live, "", typedArgs(row.args...)...)
			if err != nil || stdout != testRepo+"#42\n" || len(live.sent) != 1 {
				t.Fatalf("run() = %q, %v, sent %d, want one issue", stdout, err, len(live.sent))
			}

			if live.types[0] != row.kind {
				t.Errorf("issue type sent = %q, want %q", live.types[0], row.kind)
			}

			for _, section := range row.want {
				if !strings.Contains(live.sent[0], section) {
					t.Errorf("sent %q, want it to contain %q", live.sent[0], section)
				}
			}
		})
	}
}

// TestTypedRefusals checks that a typed issue that breaks its rules is refused with each failure in the
// message, and that nothing is sent.
func TestTypedRefusals(t *testing.T) {
	t.Parallel()

	oneOption := []string{
		flagType, typeDecision, flagTitle, "Pick the cache for builds", flagOption, "Only choice",
		"--recommend", "Other", "--reason", " ", "--undo", "Revert it.",
	}

	for _, row := range []struct {
		name string
		want []string
		args []string
	}{
		{"one option", []string{
			"a Decision takes two to five options, got 1", "--recommend must repeat", "--reason is required",
		}, oneOption},
		{
			"request with options",
			[]string{"a Request takes only --title and --question", "--question is required"},
			[]string{flagType, typeRequest, flagTitle, "Ask about it", flagOption, "a"},
		},
		{"unknown type", []string{"--type must be Decision or Request"}, []string{flagType, "Spike"}},
	} {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()

			live := newWorld(0, false)

			_, err := run(t, live, "", typedArgs(row.args...)...)
			if err == nil || len(live.sent) != 0 {
				t.Fatalf("run() error = %v, sent %d, want a refusal and nothing sent", err, len(live.sent))
			}

			for _, text := range row.want {
				if !strings.Contains(err.Error(), text) {
					t.Errorf("run() error = %q, want it to contain %q", err, text)
				}
			}
		})
	}
}

// TestTypedSecret checks that a secret in a typed field is refused by the write path.
func TestTypedSecret(t *testing.T) {
	t.Parallel()

	live := newWorld(0, true)

	_, err := run(t, live, "", typedArgs(decisionFlags("Key ghp_"+strings.Repeat("a", 36))...)...)

	failure, ok := errors.AsType[*contentports.Error](err)
	if !ok || failure.Code != contentports.CodeSecret || len(live.sent) != 0 {
		t.Errorf(
			"run() error = %v, sent %d, want code %s and nothing sent",
			err,
			len(live.sent),
			contentports.CodeSecret,
		)
	}
}
