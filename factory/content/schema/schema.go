// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package schema selects the CUE constraints for normalized content drafts.
package schema

import (
	"context"
	"errors"
	"fmt"
	"strings"
)

var errUnknownVariant = errors.New("no issue schema for variant")

// Selection names the files and definition to load together.
type Selection struct {
	Definition string
	Files      []string
}

// Validator evaluates a CUE selection against normalized JSON and exports
// the issue patterns used for title warnings and CI restatement diagnostics.
type Validator interface {
	Vet(ctx context.Context, files []string, definition string, draft []byte) error
	Patterns(ctx context.Context, shared []string) (map[string]string, error)
}

// Issue selects the type schema for an issue. The variant names are the
// shipped work types. Drafts with metadata use the full typed definition.
func Issue(variant string, hasMetadata bool) (Selection, error) {
	name := strings.ToLower(variant)
	switch name {
	case "chore", "defect", "epic", "feature", "imported", "incident", "initiative", "research", "spike", "task":
	default:
		return Selection{}, fmt.Errorf("%w %q", errUnknownVariant, variant)
	}

	definition := "#Draft & ({blocks: #Variant.blocks, metrics: #Variant.metrics, ...})"

	switch {
	case hasMetadata:
		definition = "#Draft & (#TypedIssue & #Variant)"
	case name == "incident":
		definition = "#Draft & (_IncidentBody)"
	}

	return withVariant("issue."+name+".cue", definition), nil
}

// WorkNote selects the schema for a structured issue comment.
func WorkNote() Selection {
	return withVariant("issue-comment.work-note.cue", "#Draft & (#Variant)")
}

// Review selects the body definition for a schema 1 review or the full
// definition for a schema 2 verdict. The draft supplies the event and posted flag.
func Review(hasMetadata bool) Selection {
	definition := "#ReviewBody"
	if hasMetadata {
		definition = "#Review"
	}

	return Selection{Definition: definition, Files: []string{"core.cue", "issue.cue", "review.cue"}}
}

func withVariant(file, definition string) Selection {
	return Selection{
		Definition: definition,
		Files:      []string{"core.cue", "issue.cue", "taxonomy.cue", "issue-sections.cue", file},
	}
}
