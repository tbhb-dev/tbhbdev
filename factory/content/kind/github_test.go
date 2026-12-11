// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind_test

import (
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
)

const (
	rebaseBefore = "Details\r\n\r\n \t- [ ] Rebase <!-- rebase-check -->\r\n- [ ] Other"
	rebaseAfter  = "Details\r\n\r\n \t- [x] Rebase <!-- rebase-check -->\r\n- [ ] Other"
)

func TestGitHubKinds(t *testing.T) {
	t.Parallel()

	const valePath = ".vale.ini"

	draft := kind.LintProfile{
		ValePath:    valePath,
		ValeSection: ".github/PULL_REQUEST_DRAFT.md",
		CSpell:      true,
		Rumdl:       true,
	}
	review := kind.LintProfile{
		ValePath:    valePath,
		ValeSection: ".github/PULL_REQUEST_REVIEW_DRAFT.md",
		CSpell:      false,
		Rumdl:       false,
	}
	original := doc.Parse([]byte(rebaseBefore), doc.Markdown)

	var noLint kind.LintProfile

	for _, testCase := range []struct {
		entry kind.Kind
		name  string
		body  string
		lint  kind.LintProfile
	}{
		{kind.PR(), "pull", "# Fix the tests\n\n## Why\n\nA test timed out.", draft},
		{kind.Issue(), "issue", "# Fix the tests\n\nThe test times out.", draft},
		{kind.PRComment(), "pr-comment", "The new case passed.", review},
		{kind.ReviewComment(), "review-comment", "This assertion needs an error case.", review},
		{kind.IssueComment(), "issue-comment", "The test times out on main.", review},
		{kind.RebaseRequest(original), "rebase-request", rebaseAfter, noLint},
	} {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			if testCase.entry.Name != testCase.name || testCase.entry.Lint != testCase.lint {
				t.Errorf("kind = %q with profile %+v, want %q with %+v",
					testCase.entry.Name, testCase.entry.Lint, testCase.name, testCase.lint)
			}

			var subject kind.Subject

			subject.Document = doc.Parse([]byte(testCase.body), doc.Markdown)
			if findings := testCase.entry.Validate(subject); len(findings) != 0 {
				t.Errorf("Validate() = %v, want no findings", findings)
			}
		})
	}
}

func TestGitHubBodyFindings(t *testing.T) {
	t.Parallel()

	original := doc.Parse([]byte(rebaseBefore), doc.Markdown)

	for _, testCase := range []struct {
		name  string
		body  string
		entry kind.Kind
	}{
		{"PR without title", "Body text before a title.\n\n# Late title\n", kind.PR()},
		{"issue with two titles", "# Title\n\n# Second title\n", kind.Issue()},
		{"blank comment", " \n", kind.IssueComment()},
		{"unticked checkbox", rebaseBefore, kind.RebaseRequest(original)},
		{"additional edit", rebaseAfter + " checkbox", kind.RebaseRequest(original)},
	} {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			var subject kind.Subject

			subject.Document = doc.Parse([]byte(testCase.body), doc.Markdown)
			findings := testCase.entry.Validate(subject)

			if len(findings) != 1 || findings[0].Severity != kind.Error {
				t.Errorf("Validate() = %v, want one error", findings)
			}
		})
	}
}

func TestReleaseTitleAndNotes(t *testing.T) {
	t.Parallel()

	for _, testCase := range []struct {
		name, body  string
		wantFinding bool
	}{
		{"title and notes", "# v1.2.3\n\nSkeleton release 1.2.3.\n", false},
		{"another version", "# v1.2.4\n\nSkeleton release 1.2.4.\n", true},
		{"no notes", "# v1.2.3\n", true},
		{"no title", "Skeleton release 1.2.3.\n", true},
	} {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			var subject kind.Subject

			subject.Document = doc.Parse([]byte(testCase.body), doc.Markdown)
			findings := kind.Release("v1.2.3").Validate(subject)

			if (len(findings) != 0) != testCase.wantFinding {
				t.Errorf("Validate() = %v, want finding: %t", findings, testCase.wantFinding)
			}
		})
	}
}
