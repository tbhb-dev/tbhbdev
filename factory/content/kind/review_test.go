// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind_test

import (
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
	"go.tbhb.dev/tbhbdev/factory/content/ref"
)

const (
	draftProfileSection = ".github/PULL_REQUEST_REVIEW_DRAFT.md"
	valeConfig          = ".vale.ini"
	good                = "good"
	goodDraft           = "## Summary\n\nLooks right.\n\n## Findings\n\n- F1: P2 test Missing case.\n\n" +
		"## Verification\n\n- Ran the tests.\n"
	goodReply = "Re review 12 (head 0123abcd): Fixed in the next commit.\n<!-- tbhb-reply v1 review=12 -->"
)

type bodyCase struct {
	name string
	body string
	want int
}

func check(t *testing.T, entry kind.Kind, cases []bodyCase) {
	t.Helper()

	for _, scenario := range cases {
		subject := kind.Subject{
			Ref:       reference(ref.Pull),
			Document:  doc.Parse([]byte(scenario.body), doc.Markdown),
			Selection: kind.Selection{Titles: nil},
		}

		got := entry.Validate(subject)
		if len(got) != scenario.want {
			t.Errorf("%s: Validate() = %v, want %d findings", scenario.name, got, scenario.want)
		}

		for _, finding := range got {
			if finding.Severity != kind.Error {
				t.Errorf("%s: finding %v is not an error", scenario.name, finding)
			}
		}
	}
}

func TestReviewDraftKinds(t *testing.T) {
	t.Parallel()

	cases := []bodyCase{
		{good, goodDraft, 0},
		{"no findings", "## Summary\n\nOk.\n\n## Verification\n\n- Ran it.\n", 0},
		{"missing verification", "## Summary\n\nOk.\n", 1},
		{"wrong order", "## Summary\n\n## Suggestions\n\n## Findings\n\n## Verification\n", 1},
		{"verdict section", "## Verdict\n\nGO\n\n## Verification\n", 1},
	}
	kinds := map[string]kind.Kind{
		"review-event":   kind.ReviewEvent(),
		"review-verdict": kind.ReviewVerdict(),
	}

	for name, entry := range kinds {
		if entry.Name != name {
			t.Errorf("Name = %q, want %q", entry.Name, name)
		}

		check(t, entry, cases)

		want := kind.LintProfile{ValePath: valeConfig, ValeSection: draftProfileSection, CSpell: true, Rumdl: true}
		if entry.Lint != want {
			t.Errorf("%s: Lint = %+v, want %+v", name, entry.Lint, want)
		}
	}

	if got := string(kind.ReviewEvent().Schema); !strings.Contains(got, "REQUEST_CHANGES") {
		t.Errorf("event schema = %s, want the review events", got)
	}

	if got := string(kind.ReviewVerdict().Schema); !strings.Contains(got, "NO-GO") {
		t.Errorf("verdict schema = %s, want the verdicts", got)
	}
}

func TestReviewReply(t *testing.T) {
	t.Parallel()

	entry := kind.ReviewReply()
	if entry.Name != "review-reply" {
		t.Errorf("Name = %q, want review-reply", entry.Name)
	}

	check(t, entry, []bodyCase{
		{good, goodReply, 0},
		{"trailing newline", goodReply + "\n", 0},
		{"no marker", "Re review 12 (head 0123abcd): Fixed.", 1},
		{"two lines of text", "Re review 12 (head 0123abcd): Fixed.\nMore.\n<!-- tbhb-reply v1 review=12 -->", 1},
		{"marker for another review", strings.Replace(goodReply, "review=12", "review=13", 1), 1},
		{
			"marker in text",
			"Re review 12 (head 0123abcd): <!-- tbhb-review v2 --> x\n<!-- tbhb-reply v1 review=12 -->",
			1,
		},
		{"no prefix", "Fixed.\n<!-- tbhb-reply v1 review=12 -->", 1},
	})

	want := kind.LintProfile{ValePath: valeConfig, ValeSection: draftProfileSection, CSpell: false, Rumdl: false}
	if entry.Lint != want {
		t.Errorf("Lint = %+v, want %+v", entry.Lint, want)
	}
}

func TestReviewDismissal(t *testing.T) {
	t.Parallel()

	entry := kind.ReviewDismissal()
	if entry.Name != "review-dismissal" {
		t.Errorf("Name = %q, want review-dismissal", entry.Name)
	}

	check(t, entry, []bodyCase{
		{good, "Superseded by the new head.", 0},
		{"trailing newline", "Superseded by the new head.\n", 0},
		{"limit", strings.Repeat("é", 200), 0},
		{"too long", strings.Repeat("é", 201), 1},
		{"empty", "", 1},
		{"two lines", "One.\nTwo.", 1},
		{"marker", "See <!-- tbhb-reply v1 review=1 -->.", 1},
	})

	want := kind.LintProfile{ValePath: valeConfig, ValeSection: draftProfileSection, CSpell: false, Rumdl: false}
	if entry.Lint != want {
		t.Errorf("Lint = %+v, want %+v", entry.Lint, want)
	}
}
