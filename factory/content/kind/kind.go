// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package kind declares what a kind of content is: a name, a record schema,
// a lint profile, and a pure check of one document. A Registry holds the kinds
// and finds the one that describes a reference.
package kind

import (
	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
)

// Severity ranks a finding.
type Severity int

const (
	// Error marks a finding that makes the content invalid.
	Error Severity = iota
	// Warning marks a finding that should be fixed but does not block.
	Warning
)

// Finding is one problem a kind found in a subject. Section is the title of
// the section it concerns, or empty when it concerns the whole document.
type Finding struct {
	Section  string
	Message  string
	Severity Severity
}

// LintProfile names the prose linters a kind runs and how they are set up.
// ValePath is the Vale configuration file and ValeSection the section of it
// to apply. CSpell and Rumdl turn the spelling and Markdown linters on.
type LintProfile struct {
	ValePath    string
	ValeSection string
	CSpell      bool
	Rumdl       bool
}

// Selection narrows a check to the sections with the given titles. An empty
// Selection covers the whole document.
type Selection struct {
	Titles []string
}

// Subject is the content a kind checks: the object it came from, the parsed
// document, and the part of it to check.
type Subject struct {
	Ref       ref.Ref
	Document  *doc.Document
	Selection Selection
}

// Kind describes one kind of content. It is a value of function fields
// rather than an interface so the registry can hand one back directly.
type Kind struct {
	// Name is the unique name the kind is registered under.
	Name string
	// Schema is the JSON Schema for the kind's record values.
	Schema []byte
	// Validate checks a subject. It reads only its argument, so the same
	// subject always yields the same findings.
	Validate func(subject Subject) []Finding
	// Lint is the kind's lint profile.
	Lint LintProfile
}
