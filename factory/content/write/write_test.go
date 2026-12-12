// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package write_test

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"
	"testing"
	"time"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

var errPort = errors.New("port failed")

const (
	kindName = "issue"
	newBody  = "# New\n\ntext\n"
)

// fakeWorld is every port of the writer. It logs each call by stage name, and
// naming a stage in refuse makes that stage refuse.
type fakeWorld struct {
	refuse  string
	calls   []string
	sent    []write.Sealed
	sendErr error
	target  write.Target
	// assigned is the number the target reports after a send; zero means unchanged.
	assigned int
}

func newWorld(target write.Target, refuse string) *fakeWorld {
	return &fakeWorld{refuse: refuse, calls: nil, sent: nil, sendErr: nil, assigned: 0, target: target}
}

func (world *fakeWorld) Target(context.Context, ref.Ref) (write.Target, error) {
	world.calls = append(world.calls, write.StagePrepare)

	return world.target, nil
}

func (world *fakeWorld) Check(context.Context, kind.Kind, *doc.Document) error {
	return world.step(write.StageSchema)
}

func (world *fakeWorld) Lint(context.Context, kind.LintProfile, []byte) ([]write.Finding, error) {
	return world.findings(write.StageLint)
}

func (world *fakeWorld) Scan(context.Context, []byte, ref.Visibility) ([]write.Finding, error) {
	return world.findings(write.StageScan)
}

func (world *fakeWorld) Posting(context.Context) (attribute.Trailer, bool, error) {
	return attribute.Trailer{Key: "", Value: ""}, false, world.step(write.StageAttribute)
}

func (world *fakeWorld) Live(context.Context) ([]attribute.Trailer, error) { return nil, nil }

// Write records what the transport was asked to send.
func (world *fakeWorld) Write(_ context.Context, sealed write.Sealed, _ write.ApplyOptions) (int, error) {
	world.calls = append(world.calls, write.StageWrite)
	world.sent = append(world.sent, sealed)

	return world.assigned, world.sendErr
}

func (world *fakeWorld) step(name string) error {
	world.calls = append(world.calls, name)

	if world.refuse == name {
		return errPort
	}

	return nil
}

// findings makes a stage report one finding when it is the refusing one.
func (world *fakeWorld) findings(name string) ([]write.Finding, error) {
	world.calls = append(world.calls, name)

	if world.refuse == name {
		return []write.Finding{{Rule: name, Line: 1}}, nil
	}

	return nil, nil
}

func (world *fakeWorld) writer(t *testing.T) write.Writer {
	t.Helper()

	var registry kind.Registry

	err := registry.Register(kind.Kind{
		Name:   kindName,
		Schema: []byte("{}"),
		Lint:   kind.LintProfile{ValePath: "", ValeSection: "", CSpell: false, Rumdl: false},
		Validate: func(kind.Subject) []kind.Finding {
			world.calls = append(world.calls, write.StageRules)

			if world.refuse == write.StageRules {
				return []kind.Finding{{Severity: kind.Error, Section: "", Message: write.StageRules}}
			}

			return nil
		},
	})
	if err != nil {
		t.Fatalf("Register() error = %v", err)
	}

	return write.Writer{
		Kinds: &registry, Transport: world, Schema: world, Linter: world, Scanner: world,
		Attribute: attribute.Ports{Identity: world, Trailers: world},
	}
}

func apply(t *testing.T, world *fakeWorld, expect write.Expect) (write.Sealed, error) {
	t.Helper()

	reference := issueRef()
	body := newBody
	patch := edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}

	sealed, err := world.writer(t).
		Apply(t.Context(), reference, patch, write.ApplyOptions{Expect: expect, LockHeld: false, IssueType: ""})
	if err != nil {
		return sealed, fmt.Errorf("apply: %w", err)
	}

	return sealed, nil
}

func issueRef() ref.Ref {
	return ref.Ref{Kind: kindName, Repo: ref.Repo{Owner: "o", Name: "r"}, ID: "", Commit: "", Path: "", Number: 7}
}

func noExpect() write.Expect { return write.Expect{Version: nil, Digest: [32]byte{}} }

func existing(version int64) write.Target {
	return write.Target{
		Current:    doc.Parse([]byte("# Live\n\nold\n"), doc.Markdown),
		Version:    version,
		Snapshot:   [32]byte{1},
		Visibility: ref.Public,
		Exists:     true,
	}
}

func TestStageOrder(t *testing.T) {
	t.Parallel()

	world := newWorld(existing(1), "")
	want := []string{
		write.StagePrepare,
		write.StageSchema,
		write.StageRules,
		write.StageAttribute,
		write.StageLint,
		write.StageScan,
	}

	sealed, err := apply(t, world, noExpect())
	if err != nil {
		t.Fatalf("Apply() error = %v", err)
	}

	if !slices.Equal(world.calls, want) {
		t.Errorf("calls = %v, want %v", world.calls, want)
	}

	if string(sealed.Body()) != newBody || sealed.Op() != write.Update {
		t.Errorf("sealed = %q op %v", sealed.Body(), sealed.Op())
	}
}

func TestRefusalAtEachStage(t *testing.T) {
	t.Parallel()

	tests := []struct {
		stage, code string
	}{
		{write.StageSchema, write.CodeInvalid},
		{write.StageRules, write.CodeInvalid},
		{write.StageAttribute, write.CodeTool},
		{write.StageLint, write.CodeProse},
		{write.StageScan, write.CodeSecret},
	}

	for _, test := range tests {
		t.Run(test.stage, func(t *testing.T) {
			t.Parallel()

			world := newWorld(existing(1), test.stage)

			_, err := apply(t, world, noExpect())

			var refused *write.Error
			if !errors.As(err, &refused) || refused.Stage != test.stage || refused.Code != test.code {
				t.Fatalf("Apply() error = %v, want stage %s code %s", err, test.stage, test.code)
			}

			if got := world.calls[len(world.calls)-1]; got != test.stage {
				t.Errorf("last call = %s, want %s: a later stage ran", got, test.stage)
			}
		})
	}
}

func TestStaleExpect(t *testing.T) {
	t.Parallel()

	zero := int64(0)
	tests := []struct {
		name    string
		expect  write.Expect
		live    int64
		refused bool
	}{
		{"zero is a real version", write.Expect{Version: &zero, Digest: [32]byte{}}, 1, true},
		{"zero matches live zero", write.Expect{Version: &zero, Digest: [32]byte{}}, 0, false},
		{"changed snapshot", write.Expect{Version: nil, Digest: [32]byte{2}}, 1, true},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			world := newWorld(existing(test.live), "")

			_, err := apply(t, world, test.expect)

			var refused *write.Error
			if got := errors.As(err, &refused) && refused.Code == write.CodeStale; got != test.refused {
				t.Fatalf("Apply() error = %v, refused %v, want %v", err, got, test.refused)
			}

			if test.refused && len(world.calls) != 1 {
				t.Errorf("calls = %v, want only the target read", world.calls)
			}
		})
	}
}

func TestCreate(t *testing.T) {
	t.Parallel()

	target := write.Target{Current: nil, Version: 0, Snapshot: [32]byte{}, Visibility: ref.Public, Exists: false}

	sealed, err := apply(t, newWorld(target, ""), noExpect())
	if err != nil || sealed.Op() != write.Create {
		t.Errorf("Apply() = %v, %v, want a create", sealed.Op(), err)
	}
}

// send runs one Sender over world, with an audit sink that writes to out.
func send(t *testing.T, world *fakeWorld, out *bytes.Buffer, dryRun bool) (write.Sealed, error) {
	t.Helper()

	return sendTo(t, world, issueRef(), out, dryRun)
}

// sendTo is send for the given target reference.
func sendTo(t *testing.T, world *fakeWorld, reference ref.Ref, out *bytes.Buffer, dryRun bool) (write.Sealed, error) {
	t.Helper()

	sender := write.Sender{
		Writer:    world.writer(t),
		Transport: world,
		Audit:     write.LineSink{Out: out, Now: func() time.Time { return time.Unix(1_800_000_000, 0).UTC() }},
		DryRun:    dryRun,
	}
	body := newBody

	sealed, err := sender.Send(t.Context(), reference,
		edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}, write.ApplyOptions{
			Expect: noExpect(), LockHeld: false, IssueType: "",
		})
	if err != nil {
		return sealed, fmt.Errorf("send: %w", err)
	}

	return sealed, nil
}

func TestSendSendsTheSealedBodyAndAuditsOnce(t *testing.T) {
	t.Parallel()

	world := newWorld(existing(1), "")

	var out bytes.Buffer

	sealed, err := send(t, world, &out, false)
	if err != nil {
		t.Fatalf("Send() error = %v", err)
	}

	if len(world.sent) != 1 || string(world.sent[0].Body()) != newBody {
		t.Fatalf("sent = %v, want the sealed body once", world.sent)
	}

	if lines := strings.Split(strings.TrimSuffix(out.String(), "\n"), "\n"); len(lines) != 1 {
		t.Fatalf("audit = %q, want one line", out.String())
	}

	var entry map[string]any

	err = json.Unmarshal(out.Bytes(), &entry)
	if err != nil {
		t.Fatalf("audit line is not JSON: %v", err)
	}

	digest := sha256.Sum256([]byte(newBody))
	want := map[string]any{
		"verb": "update", "repo": "o/r", "number": 7.0, "kind": kindName,
		"digest": hex.EncodeToString(digest[:]), "time": "2027-01-15T08:00:00Z",
	}

	if sealed.Digest() != digest || !maps.Equal(entry, want) {
		t.Errorf("audit entry = %v, want %v", entry, want)
	}
}

func TestSendAuditsTheNumberTheTargetAssigned(t *testing.T) {
	t.Parallel()

	world := newWorld(
		write.Target{Current: nil, Version: 0, Snapshot: [32]byte{}, Visibility: ref.Public, Exists: false},
		"",
	)
	world.assigned = 42

	created := issueRef()
	created.Number = 0

	var out bytes.Buffer

	_, err := sendTo(t, world, created, &out, false)
	if err != nil {
		t.Fatalf("Send() error = %v", err)
	}

	var entry map[string]any

	err = json.Unmarshal(out.Bytes(), &entry)
	if err != nil {
		t.Fatalf("audit line is not JSON: %v", err)
	}

	if entry["verb"] != "create" || entry["number"] != 42.0 {
		t.Errorf("audit entry = %v, want a create of issue 42", entry)
	}
}

func TestDryRunSkipsTheSendAndTheAudit(t *testing.T) {
	t.Parallel()

	world := newWorld(existing(1), "")

	var out bytes.Buffer

	sealed, err := send(t, world, &out, true)
	if err != nil || string(sealed.Body()) != newBody {
		t.Fatalf("Send() = %q, %v, want the sealed payload", sealed.Body(), err)
	}

	if len(world.sent) != 0 || out.Len() != 0 {
		t.Errorf("sent %d payloads and audited %q, want neither", len(world.sent), out.String())
	}
}

func TestFailedSendIsNotAudited(t *testing.T) {
	t.Parallel()

	world := newWorld(existing(1), "")
	world.sendErr = errPort

	var out bytes.Buffer

	_, err := send(t, world, &out, false)

	var failed *write.Error
	if !errors.As(err, &failed) || failed.Stage != write.StageWrite || failed.Code != write.CodeTool || out.Len() != 0 {
		t.Fatalf("Send() error = %v, audit = %q, want a write-stage tool error and no audit", err, out.String())
	}
}

// failingAudit is a test double for write.Audit that records nothing and fails.
type failingAudit struct{ calls int }

func (a *failingAudit) Append(context.Context, write.Entry) error {
	a.calls++

	return errPort
}

func TestFailedAuditIsAnAuditStageError(t *testing.T) {
	t.Parallel()

	world := newWorld(existing(1), "")
	audit := &failingAudit{calls: 0}
	sender := write.Sender{Writer: world.writer(t), Transport: world, Audit: audit, DryRun: false}
	body := newBody

	_, err := sender.Send(t.Context(), issueRef(),
		edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}, write.ApplyOptions{
			Expect: noExpect(), LockHeld: false, IssueType: "",
		})

	var failed *write.Error
	if !errors.As(err, &failed) || failed.Stage != write.StageAudit || audit.calls != 1 || len(world.sent) != 1 {
		t.Fatalf("Send() error = %v, audits = %d, want an audit-stage error after one send", err, audit.calls)
	}
}
