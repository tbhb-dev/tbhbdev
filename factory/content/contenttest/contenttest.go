// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package contenttest holds test fakes for the content write path. Only tests
// import it. A Sealed payload exists only when a Writer built it, so Seal runs
// a Writer whose checks all pass.
package contenttest

import (
	"context"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

// Pass is a fake of every port of a Writer except the transport. Each one
// accepts its input, reports no finding, and adds no trailer.
type Pass struct{}

// Check accepts every document.
func (Pass) Check(context.Context, kind.Kind, *doc.Document) error { return nil }

// Lint reports no finding.
func (Pass) Lint(context.Context, kind.LintProfile, []byte) ([]write.Finding, error) { return nil, nil }

// Scan reports no finding.
func (Pass) Scan(context.Context, []byte, ref.Visibility) ([]write.Finding, error) { return nil, nil }

// Posting reports no posting agent.
func (Pass) Posting(context.Context) (attribute.Trailer, bool, error) {
	return attribute.Trailer{Key: "", Value: ""}, false, nil
}

// Live reports no live trailers.
func (Pass) Live(context.Context) ([]attribute.Trailer, error) { return nil, nil }

// Seal runs body through a Writer that sends reads through transport and
// accepts every check, as the content of the file at path, and returns the
// payload. It fails the test when a stage refuses.
func Seal(t *testing.T, transport write.Transport, path, body string) write.Sealed {
	t.Helper()

	target := ref.Ref{Kind: ref.File, Repo: ref.Repo{Owner: "", Name: ""}, ID: "", Commit: "", Path: path, Number: 0}
	patch := edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}

	return SealPatch(t, transport, target, patch)
}

// SealPatch runs patch through a Writer that accepts every check, for a kind
// named by target, and returns the payload. It fails the test when a stage
// refuses.
func SealPatch(t *testing.T, transport write.Transport, target ref.Ref, patch edit.Patch) write.Sealed {
	t.Helper()

	var registry kind.Registry

	err := registry.Register(kind.Kind{
		Name:     string(target.Kind),
		Schema:   nil,
		Validate: func(kind.Subject) []kind.Finding { return nil },
		Lint:     kind.LintProfile{ValePath: "", ValeSection: "", CSpell: false, Rumdl: false},
	})
	if err != nil {
		t.Fatalf("contenttest: register the kind: %v", err)
	}

	writer := write.Writer{
		Kinds: &registry, Transport: transport, Schema: Pass{}, Linter: Pass{}, Scanner: Pass{},
		Attribute: attribute.Ports{Identity: Pass{}, Trailers: Pass{}}, Audit: nil,
	}
	options := write.ApplyOptions{
		Expect:   write.Expect{Version: nil, Digest: [32]byte{}},
		LockHeld: false,
		DryRun:   false,
	}

	sealed, err := writer.Apply(t.Context(), target, patch, options)
	if err != nil {
		t.Fatalf("contenttest: seal %s: %v", target.Path, err)
	}

	return sealed
}
