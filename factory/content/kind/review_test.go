// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind_test

import (
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
)

const (
	draft      = "## Summary\n\nLooks fine.\n\n## Verification\n\n- ran the tests\n"
	replyMark  = "<!-- tbhb-reply v1 review=7 -->"
	validReply = "Re review 7 (head 0123abcd): fixed in the next commit\n" + replyMark + "\n"
)

func subject(text string) kind.Subject {
	return kind.Subject{
		Ref:       reference("review"),
		Document:  doc.Parse([]byte(text), doc.Markdown),
		Selection: kind.Selection{Titles: nil},
	}
}

func TestReviewBodies(t *testing.T) {
	t.Parallel()

	cases := []struct {
		name    string
		kind    kind.Kind
		text    string
		wantBad bool
	}{
		{"event ok", kind.ReviewEvent(), draft, false},
		{"event no summary", kind.ReviewEvent(), "## Verification\n\n- ran\n", true},
		{"event no verification", kind.ReviewEvent(), "## Summary\n\nFine.\n", true},
		{"verdict ok", kind.ReviewVerdict(), draft, false},
		{"verdict standalone verdict section", kind.ReviewVerdict(), "## Verdict\n\nGO\n", true},
		{"reply ok", kind.ReviewReply(), validReply, false},
		{"reply without marker", kind.ReviewReply(), "Re review 7 (head 0123abcd): hi\n", true},
		{"reply two lines", kind.ReviewReply(), "Re review 7 (head 0123abcd): a\nb\n" + replyMark + "\n", true},
		{"reply text with marker", kind.ReviewReply(), "<!-- tbhb-review v2 x -->\n" + replyMark + "\n", true},
		{"dismissal ok", kind.ReviewDismissal(), "Superseded by the next head.\n", false},
		{"dismissal empty", kind.ReviewDismissal(), "\n", true},
		{"dismissal two lines", kind.ReviewDismissal(), "one\ntwo\n", true},
		{"dismissal 200 characters", kind.ReviewDismissal(), strings.Repeat("é", 200), false},
		{"dismissal 201 characters", kind.ReviewDismissal(), strings.Repeat("é", 201), true},
		{"dismissal marker", kind.ReviewDismissal(), "<!--  tbhb-review", true},
	}

	for _, test := range cases {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			findings := test.kind.Validate(subject(test.text))
			if (len(findings) > 0) != test.wantBad {
				t.Errorf("Validate() = %v, want findings: %v", findings, test.wantBad)
			}

			for _, finding := range findings {
				if finding.Severity != kind.Error {
					t.Errorf("finding %v is not an error", finding)
				}
			}
		})
	}
}

func TestReviewProfiles(t *testing.T) {
	t.Parallel()

	cases := []struct {
		kind  kind.Kind
		name  string
		rumdl bool
	}{
		{kind.ReviewEvent(), "review-event", true},
		{kind.ReviewVerdict(), "review-verdict", true},
		{kind.ReviewReply(), "review-reply", false},
		{kind.ReviewDismissal(), "review-dismissal", false},
	}

	var registry kind.Registry

	for _, test := range cases {
		if test.kind.Name != test.name {
			t.Errorf("name = %q, want %q", test.kind.Name, test.name)
		}

		if test.kind.Lint.Rumdl != test.rumdl || !test.kind.Lint.CSpell || test.kind.Lint.ValePath == "" {
			t.Errorf("%s lint = %+v, want Vale and CSpell on, Rumdl %v", test.name, test.kind.Lint, test.rumdl)
		}

		if len(test.kind.Schema) == 0 {
			t.Errorf("%s has no schema", test.name)
		}

		err := registry.Register(test.kind)
		if err != nil {
			t.Errorf("Register(%s) error = %v", test.name, err)
		}
	}
}

func TestReviewSchemas(t *testing.T) {
	t.Parallel()

	if !strings.Contains(string(kind.ReviewEvent().Schema), "REQUEST_CHANGES") {
		t.Error("event schema does not list the review events")
	}

	if !strings.Contains(string(kind.ReviewVerdict().Schema), "NO-GO") {
		t.Error("verdict schema does not list the verdicts")
	}
}
