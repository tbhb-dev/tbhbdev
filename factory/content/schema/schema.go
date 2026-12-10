// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package schema chooses the CUE schema files and definition that check a
// draft, as the Python content vet and review checks choose them. It names
// files only; the adapter that runs cue finds them.
package schema

import (
	"errors"
	"fmt"
	"slices"
	"strings"
)

// ErrUnknownType means no issue schema exists for the issue type.
var ErrUnknownType = errors.New("no issue schema for the type")

// Selection is the schema files to load, by file name, and the CUE definition
// the draft must satisfy.
type Selection struct {
	Files      []string
	Definition string
}

var issueTypes = []string{
	"chore", "defect", "epic", "feature", "imported",
	"incident", "initiative", "research", "spike", "task",
}

func work(variantFile, definition string) Selection {
	return Selection{
		Files:      []string{"core.cue", "issue.cue", "taxonomy.cue", "issue-sections.cue", variantFile},
		Definition: "#Draft & (" + definition + ")",
	}
}

// Issue selects the schema for an issue of the type. With metadata the draft
// must be a typed issue. Without it only the blocks and metrics are checked,
// and an incident also takes its body rules.
func Issue(issueType string, withMetadata bool) (Selection, error) {
	issueType = strings.ToLower(issueType)
	if !slices.Contains(issueTypes, issueType) {
		return Selection{}, fmt.Errorf("%w: %q", ErrUnknownType, issueType)
	}

	file := "issue." + issueType + ".cue"

	switch {
	case withMetadata:
		return work(file, "#TypedIssue & #Variant"), nil
	case issueType == "incident":
		return work(file, "_IncidentBody"), nil
	default:
		return work(file, "{blocks: #Variant.blocks, metrics: #Variant.metrics, ...}"), nil
	}
}

// WorkNote selects the schema for a work note comment.
func WorkNote() Selection {
	return work("issue-comment.work-note.cue", "#Variant")
}

// Review selects the schema for a review. A schema 1 review has no metadata
// and selects the body definition. A schema 2 review selects with its metadata.
func Review(withMetadata bool) Selection {
	definition := "#ReviewBody"
	if withMetadata {
		definition = "#Review"
	}

	return Selection{Files: []string{"core.cue", "issue.cue", "review.cue"}, Definition: definition}
}
