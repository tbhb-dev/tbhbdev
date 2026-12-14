// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package schema_test

import (
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/schema"
)

const (
	coreFile  = "core.cue"
	issueFile = "issue.cue"
)

func TestIssueSelection(t *testing.T) {
	t.Parallel()

	const (
		body     = "#Draft & ({blocks: #Variant.blocks, metrics: #Variant.metrics, ...})"
		incident = "#Draft & (_IncidentBody)"
		typed    = "#Draft & (#TypedIssue & #Variant)"
	)

	for _, testCase := range []struct {
		variant, file, body string
	}{
		{"Change", "issue.change.cue", body},
		{"Chore", "issue.chore.cue", body},
		{"Decision", "issue.decision.cue", body},
		{"Defect", "issue.defect.cue", body},
		{"Epic", "issue.epic.cue", body},
		{"Feature", "issue.feature.cue", body},
		{"Imported", "issue.imported.cue", body},
		{"Incident", "issue.incident.cue", incident},
		{"Initiative", "issue.initiative.cue", body},
		{"Plan", "issue.plan.cue", body},
		{"Problem", "issue.problem.cue", "#Draft & (_ProblemBody)"},
		{"Research", "issue.research.cue", body},
		{"Spike", "issue.spike.cue", body},
		{"Task", "issue.task.cue", body},
	} {
		t.Run(testCase.variant, func(t *testing.T) {
			t.Parallel()

			files := []string{coreFile, issueFile, "taxonomy.cue", "issue-sections.cue", testCase.file}

			for _, check := range []struct {
				definition string
				metadata   bool
			}{{typed, true}, {testCase.body, false}} {
				got, err := schema.Issue(testCase.variant, check.metadata)
				if err != nil {
					t.Fatal(err)
				}

				assertSelection(t, got, files, check.definition)
			}
		})
	}

	_, err := schema.Issue("unknown", true)
	if err == nil {
		t.Error("Issue accepted an unknown variant")
	}
}

func TestCommentAndReviewSelections(t *testing.T) {
	t.Parallel()

	assertSelection(t, schema.WorkNote(), []string{
		coreFile, issueFile, "taxonomy.cue", "issue-sections.cue", "issue-comment.work-note.cue",
	}, "#Draft & (#Variant)")

	review := []string{coreFile, issueFile, "review.cue"}
	assertSelection(t, schema.Review(false), review, "#ReviewBody")
	assertSelection(t, schema.Review(true), review, "#Review")
}

func assertSelection(t *testing.T, got schema.Selection, files []string, definition string) {
	t.Helper()

	if !slices.Equal(got.Files, files) || got.Definition != definition {
		t.Errorf("selection = %+v, want %v with %q", got, files, definition)
	}
}
