// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind_test

import (
	"encoding/json"
	"slices"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
)

func TestReviewBodies(t *testing.T) {
	t.Parallel()

	const (
		draft = "## Summary\n\nThe cache can retain stale entries.\n\n## Verification\n\n- Ran cache tests.\n"
		reply = "Re review 12 (head 01234567): Fixed the cache."
		mark  = "<!-- tbhb-reply v1 review=12 -->"
	)

	for _, test := range []struct {
		content kind.Kind
		valid   string
		invalid []string
		format  doc.Format
	}{
		{kind.ReviewEvent(), draft, []string{"## Summary\n\nNo verification."}, doc.Markdown},
		{kind.ReviewVerdict(), draft, []string{"## Verification\n\n- Read the diff.\n" + draft}, doc.Markdown},
		{kind.ReviewReply(), reply + "\r\n" + mark + "\n", []string{
			reply, mark, reply + "\nSecond line.\n" + mark, reply + " " + mark + "\n" + mark,
		}, doc.Text},
		{kind.ReviewDismissal(), strings.Repeat("é", 200), []string{
			"", "Superseded.\n", "Two\u2028lines.", strings.Repeat("é", 201), "Superseded. " + mark,
		}, doc.Text},
	} {
		t.Run(test.content.Name, func(t *testing.T) {
			t.Parallel()

			var subject kind.Subject

			subject.Document = doc.Parse([]byte(test.valid), test.format)
			if got := test.content.Validate(subject); len(got) != 0 {
				t.Errorf("valid body: got %v, want no findings", got)
			}

			for _, body := range test.invalid {
				subject.Document = doc.Parse([]byte(body), test.format)
				if got := test.content.Validate(subject); len(got) == 0 || got[0].Severity != kind.Error {
					t.Errorf("invalid body %q: got %v, want an error", body, got)
				}
			}
		})
	}
}

func TestReviewProfiles(t *testing.T) {
	t.Parallel()

	draft := kind.LintProfile{
		ValePath:    ".vale.ini",
		ValeSection: ".github/PULL_REQUEST_REVIEW_DRAFT.md",
		CSpell:      false,
		Rumdl:       false,
	}

	var plain kind.LintProfile

	for _, test := range []struct {
		content  kind.Kind
		name     string
		required string
		profile  kind.LintProfile
	}{
		{kind.ReviewEvent(), "review-event", "event", draft},
		{kind.ReviewVerdict(), "review-verdict", "verdict", draft},
		{kind.ReviewReply(), "review-reply", "", plain},
		{kind.ReviewDismissal(), "review-dismissal", "", plain},
	} {
		if test.content.Name != test.name || test.content.Lint != test.profile {
			t.Errorf("%s: got name %q and profile %+v", test.name, test.content.Name, test.content.Lint)
		}

		schema := test.content.Schema
		if test.required == "" {
			if len(schema) != 0 {
				t.Errorf("%s: got schema %s, want no schema", test.name, schema)
			}

			continue
		}

		var record struct {
			Required []string `json:"required"`
		}

		err := json.Unmarshal(schema, &record)
		if err != nil || !slices.Contains(record.Required, test.required) {
			t.Errorf("%s: want schema requiring %q, got %s (decode error %v)", test.name, test.required, schema, err)
		}
	}
}
