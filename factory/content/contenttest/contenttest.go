// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package contenttest holds fakes of the write pipeline's ports for tests of
// the packages that build on it.
package contenttest

import (
	"context"
	"errors"
	"fmt"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

// ErrRefused is the cause of a refusal that a World makes.
var ErrRefused = errors.New("contenttest: stage refused")

// World answers every port of write.Writer. It logs each call by stage name.
// Naming a stage in Refuse makes that stage refuse.
type World struct {
	// Refuse is the stage that refuses, or empty for none.
	Refuse string
	// Calls lists the stages that ran, in order.
	Calls []string
	// Existing is the target that the transport reports.
	Existing write.Target
}

// Target reports Existing.
func (w *World) Target(context.Context, ref.Ref) (write.Target, error) {
	w.Calls = append(w.Calls, write.StagePrepare)

	return w.Existing, nil
}

// Check is the schema port.
func (w *World) Check(context.Context, kind.Kind, *doc.Document) error {
	return w.step(write.StageSchema)
}

// Lint is the lint port.
func (w *World) Lint(context.Context, kind.LintProfile, []byte) ([]write.Finding, error) {
	return w.findings(write.StageLint)
}

// Scan is the scan port.
func (w *World) Scan(context.Context, []byte, ref.Visibility) ([]write.Finding, error) {
	return w.findings(write.StageScan)
}

// Posting is the identity port. It reports no poster.
func (w *World) Posting(context.Context) (attribute.Trailer, bool, error) {
	return attribute.Trailer{Key: "", Value: ""}, false, w.step(write.StageAttribute)
}

// Live is the trailer port. It reports no trailers.
func (*World) Live(context.Context) ([]attribute.Trailer, error) { return nil, nil }

// Seal runs a patch that sets the whole body of target through a Writer built
// on w, and returns the payload. The write is an update when Existing exists.
func (w *World) Seal(t *testing.T, target ref.Ref, body string) write.Sealed {
	t.Helper()

	var registry kind.Registry

	err := registry.Register(kind.Kind{
		Name:     string(target.Kind),
		Schema:   nil,
		Lint:     kind.LintProfile{ValePath: "", ValeSection: "", CSpell: false, Rumdl: false},
		Validate: func(kind.Subject) []kind.Finding { return nil },
	})
	if err != nil {
		t.Fatalf("Register() error = %v", err)
	}

	writer := write.Writer{
		Kinds: &registry, Transport: w, Schema: w, Linter: w, Scanner: w,
		Attribute: attribute.Ports{Identity: w, Trailers: w},
	}
	patch := edit.Patch{Title: nil, Body: &body, Record: nil, Meta: nil, Sections: nil}

	sealed, err := writer.Apply(
		t.Context(),
		target,
		patch,
		write.ApplyOptions{Expect: write.Expect{Version: nil, Digest: [32]byte{}}, LockHeld: false},
	)
	if err != nil {
		t.Fatalf("Apply() error = %v", err)
	}

	return sealed
}

func (w *World) step(name string) error {
	w.Calls = append(w.Calls, name)

	if w.Refuse == name {
		return fmt.Errorf("%w: %s", ErrRefused, name)
	}

	return nil
}

// findings makes a stage report one finding when it is the refusing one.
func (w *World) findings(name string) ([]write.Finding, error) {
	w.Calls = append(w.Calls, name)

	if w.Refuse == name {
		return []write.Finding{{Rule: name, Line: 1}}, nil
	}

	return nil, nil
}
