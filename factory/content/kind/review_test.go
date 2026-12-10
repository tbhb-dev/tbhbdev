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
		text    string
		kind    kind.Kind
		wantBad bool
	}{
		{"event ok", draft, kind.ReviewEvent(), false},
		{"event no summary", "## Verification\n\n- ran\n", kind.ReviewEvent(), true},
		{"event no verification", "## Summary\n\nFine.\n", kind.ReviewEvent(), true},
		{"verdict ok", draft, kind.ReviewVerdict(), false},
		{"verdict standalone verdict section", "## Verdict\n\nGO\n", kind.ReviewVerdict(), true},
		{"reply ok", validReply, kind.ReviewReply(), false},
		{"reply without marker", "Re review 7 (head 0123abcd): hi\n", kind.ReviewReply(), true},
		{"reply two lines", "Re review 7 (head 0123abcd): a\nb\n" + replyMark + "\n", kind.ReviewReply(), true},
		{"reply text with marker", "<!-- tbhb-review v2 x -->\n" + replyMark + "\n", kind.ReviewReply(), true},
		{"dismissal ok", "Superseded by the next head.\n", kind.ReviewDismissal(), false},
		{"dismissal empty", "\n", kind.ReviewDismissal(), true},
		{"dismissal two lines", "one\ntwo\n", kind.ReviewDismissal(), true},
		{"dismissal 200 characters", strings.Repeat("é", 200), kind.ReviewDismissal(), false},
		{"dismissal 201 characters", strings.Repeat("é", 201), kind.ReviewDismissal(), true},
		{"dismissal marker", "<!--  tbhb-review", kind.ReviewDismissal(), true},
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
		name  string
		kind  kind.Kind
		rumdl bool
	}{
		{"review-event", kind.ReviewEvent(), true},
		{"review-verdict", kind.ReviewVerdict(), true},
		{"review-reply", kind.ReviewReply(), false},
		{"review-dismissal", kind.ReviewDismissal(), false},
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
