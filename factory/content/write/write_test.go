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
	refuse string
	calls  []string
	sent   []write.Sealed
	target write.Target
}

func newWorld(target write.Target, refuse string) *fakeWorld {
	return &fakeWorld{refuse: refuse, calls: nil, sent: nil, target: target}
}

func (world *fakeWorld) Target(context.Context, ref.Ref) (write.Target, error) {
	world.calls = append(world.calls, write.StagePrepare)

	return world.target, nil
}

func (world *fakeWorld) Write(_ context.Context, sealed write.Sealed, _ write.ApplyOptions) error {
	world.calls = append(world.calls, write.StageWrite)

	if world.refuse == write.StageWrite {
		return errPort
	}

	world.sent = append(world.sent, sealed)

	return nil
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
		Attribute: attribute.Ports{Identity: world, Trailers: world}, Audit: nil,
	}
}

func apply(t *testing.T, world *fakeWorld, expect write.Expect) (write.Sealed, error) {
	t.Helper()

	reference := ref.Ref{Kind: kindName, Repo: ref.Repo{Owner: "o", Name: "r"}, ID: "", Commit: "", Path: "", Number: 7}
	body := newBody
	patch := edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}

	sealed, err := world.writer(t).
		Apply(t.Context(), reference, patch, write.ApplyOptions{Expect: expect, LockHeld: false, DryRun: false})
	if err != nil {
		return sealed, fmt.Errorf("apply: %w", err)
	}

	return sealed, nil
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

// send seals a body for issue 7, then sends it with an audit sink that writes to the returned buffer.
func send(t *testing.T, world *fakeWorld, dryRun bool) (*bytes.Buffer, error) {
	t.Helper()

	sealed, err := apply(t, world, noExpect())
	if err != nil {
		t.Fatalf("Apply() error = %v", err)
	}

	out := new(bytes.Buffer)
	moment := time.Date(2026, time.December, 11, 1, 2, 3, 0, time.UTC)
	writer := world.writer(t)
	writer.Audit = write.JSONLines{Out: out, Now: func() time.Time { return moment }, Caller: "tbhbdev"}

	err = writer.Send(t.Context(), sealed, write.ApplyOptions{Expect: noExpect(), LockHeld: false, DryRun: dryRun})
	if err != nil {
		return out, fmt.Errorf("send: %w", err)
	}

	return out, nil
}

func TestSendWritesAndAuditsOnce(t *testing.T) {
	t.Parallel()

	world := newWorld(existing(1), "")

	out, err := send(t, world, false)
	if err != nil {
		t.Fatal(err)
	}

	if len(world.sent) != 1 || string(world.sent[0].Body()) != newBody {
		t.Fatalf("sent = %v, want the sealed body once", world.sent)
	}

	lines := strings.Split(strings.TrimSuffix(out.String(), "\n"), "\n")
	if len(lines) != 1 {
		t.Fatalf("audit = %q, want one line", out.String())
	}

	var got map[string]any

	err = json.Unmarshal([]byte(lines[0]), &got)
	if err != nil {
		t.Fatal(err)
	}

	digest := sha256.Sum256([]byte(newBody))
	want := map[string]any{
		"time": "2026-12-11T01:02:03Z", "verb": "update", "caller": "tbhbdev", "repo": "o/r",
		"number": float64(7), "scan": "clean", "kind": kindName, "digest": hex.EncodeToString(digest[:]),
	}

	if !maps.Equal(got, want) {
		t.Errorf("audit = %v, want %v", got, want)
	}
}

func TestDryRunSkipsTheSendAndTheAudit(t *testing.T) {
	t.Parallel()

	world := newWorld(existing(1), "")

	out, err := send(t, world, true)
	if err != nil {
		t.Fatal(err)
	}

	if len(world.sent) != 0 || out.Len() != 0 {
		t.Errorf("sent = %v, audit = %q, want neither", world.sent, out.String())
	}
}

func TestFailedSendWritesNoAuditLine(t *testing.T) {
	t.Parallel()

	out, err := send(t, newWorld(existing(1), write.StageWrite), false)

	var refused *write.Error
	if !errors.As(err, &refused) || refused.Stage != write.StageWrite || refused.Code != write.CodeTool {
		t.Fatalf("Send() error = %v, want a tool refusal at the write stage", err)
	}

	if out.Len() != 0 {
		t.Errorf("audit = %q, want none", out.String())
	}
}
