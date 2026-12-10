// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package contenttest provides in-memory ports for content writer tests.
package contenttest

import (
	"context"
	"errors"

	"go.tbhb.dev/tbhbdev/factory/content/attribute"
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
	"go.tbhb.dev/tbhbdev/factory/content/write"
)

var errPort = errors.New("port failed")

// Fake records calls by stage and refuses at the stage named by Refuse.
// Its zero value allows all checks.
type Fake struct {
	Calls      []string
	Refuse     string
	LiveTarget write.Target
}

// Target returns the configured target and records the read.
func (f *Fake) Target(context.Context, ref.Ref) (write.Target, error) {
	return f.LiveTarget, f.step(write.StagePrepare)
}

// Write records the write and returns the sealed reference.
func (f *Fake) Write(_ context.Context, sealed write.Sealed, _ write.ApplyOptions) (write.Result, error) {
	return write.Result{Ref: sealed.Ref()}, f.step(write.StageWrite)
}

// Check records the schema check and returns a configured refusal.
func (f *Fake) Check(context.Context, kind.Kind, *doc.Document) error {
	return f.step(write.StageSchema)
}

// Lint records the lint check and returns a finding on refusal.
func (f *Fake) Lint(context.Context, kind.LintProfile, []byte) ([]write.Finding, error) {
	return f.findings(write.StageLint)
}

// Scan records the scan and returns a finding on refusal.
func (f *Fake) Scan(context.Context, []byte, ref.Visibility) ([]write.Finding, error) {
	return f.findings(write.StageScan)
}

// Posting records attribution and supplies no posting trailer.
func (f *Fake) Posting(context.Context) (attribute.Trailer, bool, error) {
	return attribute.Trailer{}, false, f.step(write.StageAttribute)
}

// Live supplies no existing trailers.
func (*Fake) Live(context.Context) ([]attribute.Trailer, error) { return nil, nil }

func (f *Fake) step(stage string) error {
	f.Calls = append(f.Calls, stage)
	if f.Refuse == stage {
		return errPort
	}

	return nil
}

func (f *Fake) findings(stage string) ([]write.Finding, error) {
	f.Calls = append(f.Calls, stage)
	if f.Refuse == stage {
		return []write.Finding{{Rule: stage, Line: 1}}, nil
	}

	return nil, nil
}
