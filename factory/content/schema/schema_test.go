// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package schema_test

import (
	"errors"
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/schema"
)

func shared() []string {
	return []string{"core.cue", "issue.cue", "taxonomy.cue"}
}

func TestIssueSelectionsMatchContentVet(t *testing.T) {
	t.Parallel()

	allTypes := []string{
		"chore", "defect", "epic", "feature", "imported",
		"incident", "initiative", "research", "spike", "task",
	}

	for _, issueType := range allTypes {
		files := append(shared(), "issue-sections.cue", "issue."+issueType+".cue")

		body := "#Draft & ({blocks: #Variant.blocks, metrics: #Variant.metrics, ...})"
		if issueType == "incident" {
			body = "#Draft & (_IncidentBody)"
		}

		cases := map[bool]schema.Selection{
			true:  {Definition: "#Draft & (#TypedIssue & #Variant)", Files: files},
			false: {Definition: body, Files: files},
		}

		for withMetadata, want := range cases {
			got, err := schema.Issue(issueType, withMetadata)
			if err != nil || !slices.Equal(got.Files, want.Files) || got.Definition != want.Definition {
				t.Errorf("Issue(%q, %v) = %+v, %v; want %+v", issueType, withMetadata, got, err, want)
			}
		}
	}
}

func TestIssueFoldsCaseAndRefusesUnknownTypes(t *testing.T) {
	t.Parallel()

	got, err := schema.Issue("Epic", true)
	if err != nil || got.Files[len(got.Files)-1] != "issue.epic.cue" {
		t.Errorf("Issue(Epic) = %+v, %v", got, err)
	}

	_, err = schema.Issue("default", true)
	if !errors.Is(err, schema.ErrUnknownType) {
		t.Errorf("Issue(default) error = %v, want ErrUnknownType", err)
	}
}

func TestWorkNoteAndReviewSelections(t *testing.T) {
	t.Parallel()

	note := schema.WorkNote()

	wantNote := append(shared(), "issue-sections.cue", "issue-comment.work-note.cue")

	if !slices.Equal(note.Files, wantNote) || note.Definition != "#Draft & (#Variant)" {
		t.Errorf("WorkNote() = %+v", note)
	}

	wantReview := []string{"core.cue", "issue.cue", "review.cue"}

	for withMetadata, definition := range map[bool]string{false: "#ReviewBody", true: "#Review"} {
		got := schema.Review(withMetadata)
		if !slices.Equal(got.Files, wantReview) || got.Definition != definition {
			t.Errorf("Review(%v) = %+v, want definition %s", withMetadata, got, definition)
		}
	}
}
