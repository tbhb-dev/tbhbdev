// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind_test

import (
	"errors"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
)

const issueName = "issue"

func issueKind() kind.Kind {
	return kind.Kind{
		Name:   issueName,
		Schema: []byte("{}"),
		Lint:   kind.LintProfile{ValePath: "", ValeSection: "", CSpell: false, Rumdl: false},
		Validate: func(kind.Subject) []kind.Finding {
			return []kind.Finding{{Severity: kind.Warning, Section: "", Message: issueName}}
		},
	}
}

func reference(name ref.KindName) ref.Ref {
	return ref.Ref{Kind: name, Repo: ref.Repo{Owner: "o", Name: "r"}, ID: "", Commit: "", Path: "", Number: 7}
}

func TestRegisterAndForRef(t *testing.T) {
	t.Parallel()

	var registry kind.Registry

	err := registry.Register(issueKind())
	if err != nil {
		t.Fatalf("Register() error = %v", err)
	}

	issue := reference(ref.Issue)

	got, err := registry.ForRef(issue)
	if err != nil {
		t.Fatalf("ForRef() error = %v", err)
	}

	if got.Name != issueName {
		t.Errorf("ForRef() name = %q, want issue", got.Name)
	}

	findings := got.Validate(kind.Subject{Ref: issue, Document: nil, Selection: kind.Selection{Titles: nil}})
	if len(findings) != 1 || findings[0].Severity != kind.Warning {
		t.Errorf("Validate() = %v, want one warning", findings)
	}
}

func TestRegisterDuplicate(t *testing.T) {
	t.Parallel()

	var registry kind.Registry

	err := registry.Register(issueKind())
	if err != nil {
		t.Fatalf("Register() error = %v", err)
	}

	err = registry.Register(issueKind())
	if !errors.Is(err, kind.ErrDuplicateKind) {
		t.Errorf("Register() error = %v, want ErrDuplicateKind", err)
	}
}

func TestForRefUnknownKind(t *testing.T) {
	t.Parallel()

	pull := reference(ref.Pull)

	var registry kind.Registry

	_, err := registry.ForRef(pull)
	if !errors.Is(err, kind.ErrUnknownKind) {
		t.Errorf("ForRef() on empty registry error = %v, want ErrUnknownKind", err)
	}

	err = registry.Register(issueKind())
	if err != nil {
		t.Fatalf("Register() error = %v", err)
	}

	_, err = registry.ForRef(pull)
	if !errors.Is(err, kind.ErrUnknownKind) {
		t.Errorf("ForRef() error = %v, want ErrUnknownKind", err)
	}
}

func TestNewRegistryFindsEveryKind(t *testing.T) {
	t.Parallel()

	registry, err := kind.NewRegistry()
	if err != nil {
		t.Fatalf("NewRegistry() error = %v", err)
	}

	for _, name := range []string{
		"commit", "merge-commit", "decision-record",
		"review-event", "review-verdict", "review-reply", "review-dismissal",
		string(ref.Pull), string(ref.Issue), "pr-comment", "review-comment", "issue-comment",
	} {
		got, found := registry.ForRef(reference(ref.KindName(name)))
		if found != nil || got.Name != name {
			t.Errorf("ForRef(%q) = %q, %v", name, got.Name, found)
		}
	}
}
