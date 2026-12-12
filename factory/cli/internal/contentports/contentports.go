// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package contentports holds the types a content transport and the command line share.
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

// Op is what a Payload does to its Ref. The zero value writes an issue.
type Op int

// The writes a transport performs. Every write on a Ref with a number first checks that the live
// issue or pull request is still the one whose Snapshot the caller read.
const (
	// OpIssue creates an issue when Ref.Number is zero, and updates its title and body otherwise.
	OpIssue Op = iota
	// OpComment adds a comment with Body to the issue or pull request Ref.Number.
	OpComment
	// OpPRCreate opens a pull request from Head into Base with Title and Body.
	OpPRCreate
	// OpPREdit replaces the title and body of pull request Ref.Number.
	OpPREdit
	// OpPRTitle replaces only the title of pull request Ref.Number.
	OpPRTitle
	// OpPRClose closes pull request Ref.Number without merging it.
	OpPRClose
	// OpRelease creates a draft release for Tag with Title and the notes in Body.
	OpRelease
)

// Payload is a checked write. A write on a Ref with a number is refused with CodeStale when the
// target is no longer the one whose Snapshot the caller read.
type Payload struct {
	Title string
	Body  string
	// Head and Base name the branches of OpPRCreate.
	Head string
	Base string
	// Tag names the tag of OpRelease.
	Tag  string
	Ref  Ref
	Seen [32]byte
	Op   Op
}

// Result names the issue or pull request a write reached.
type Result struct {
	Number int
}

// PullRef names a branch and the commit GitHub reported for it.
type PullRef struct {
	Ref string `json:"ref"`
	SHA string `json:"sha"`
}

// PullSummary is the part of a pull request available in a repository listing.
type PullSummary struct {
	Head   PullRef  `json:"head"`
	Base   PullRef  `json:"base"`
	Title  string   `json:"title"`
	State  string   `json:"state"`
	Author string   `json:"author"`
	Labels []string `json:"labels"`
	Number int      `json:"number"`
	Draft  bool     `json:"draft"`
}

// PullView adds the merge state and changed paths returned by the detail endpoints.
type PullView struct {
	*PullSummary

	MergeState string   `json:"mergeState"`
	Files      []string `json:"files"`
}

// Transport reads and writes content on one host.
type Transport interface {
	Target(ctx context.Context, ref Ref) (Target, error)
	Write(ctx context.Context, payload Payload) (Result, error)
}
