// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package contentports holds the types a content transport and the command line share:
// the target of a write, the payload sent, and the error codes of the content domain.
package contentports

import (
	"context"
	"fmt"
)

// Error codes of the content domain.
const (
	CodeInvalid = "content.invalid"
	CodeProse   = "content.prose"
	CodeSecret  = "content.secret"
	CodeTool    = "content.tool"
	CodeStale   = "content.stale"
	CodeAuth    = "content.auth"
)

// Error is a refused or failed content operation. The command line maps its code to an exit class.
type Error struct {
	Cause error
	Code  string
}

func (e *Error) Error() string { return fmt.Sprintf("%s: %v", e.Code, e.Cause) }

func (e *Error) Unwrap() error { return e.Cause }

// Ref names an issue. A zero Number names an issue that is yet to be created.
type Ref struct {
	Owner  string
	Repo   string
	Number int
}

// Target is what a transport knows about a reference before a write.
type Target struct {
	// Snapshot is the digest of the live title, body, labels and state.
	Snapshot [32]byte
	// Version is the issue's integer version, or zero when it has none.
	Version int64
	Exists  bool
	Private bool
}

// Payload is a checked write. A zero Ref.Number creates an issue; otherwise the issue is updated
// when it is still the one whose Snapshot the caller read.
type Payload struct {
	Ref   Ref
	Title string
	Body  string
	Seen  [32]byte
}

// Result names the issue a write reached.
type Result struct {
	URL    string
	Number int
}

// Transport reads and writes content on one host.
type Transport interface {
	Target(ctx context.Context, ref Ref) (Target, error)
	Write(ctx context.Context, payload Payload) (Result, error)
}
