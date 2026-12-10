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

func TestMessageAndRecordBodies(t *testing.T) {
	t.Parallel()

	const (
		subject = "feat(content): add the commit kind"
		merged  = subject + " (#7)"
		title   = "# Use one kind per format\n\nWe chose it.\n"
	)

	for _, test := range []struct {
		content kind.Kind
		valid   []string
		invalid []string
		format  doc.Format
	}{
		{kind.Commit(), []string{subject, subject + "\r\n\nBody.\n", "Revert \"wip\"", "chore(deps): update a very long package name " + strings.Repeat("x", 40)},
			[]string{"", "update", "feat: wip", "fixup! " + subject, "rescue: " + subject, "fix: fix", strings.Repeat("a", 73),
				"feat: " + strings.Repeat("a", 70), "Add a thing"}, doc.Text},
		{kind.MergeCommit(), []string{merged + "\n\nBody.\n"},
			[]string{merged, subject + "\n\nBody.\n", merged + "\n\n \n"}, doc.Text},
		{kind.DecisionRecord(), []string{title, "\n" + title + "\n## Context\n\nWhy.\n"},
			[]string{"", "No title.\n", "## Context\n\n" + title, title + "\n# Second\n", "#\n"}, doc.Markdown},
	} {
		t.Run(test.content.Name, func(t *testing.T) {
			t.Parallel()

			var check kind.Subject

			for _, body := range test.valid {
				check.Document = doc.Parse([]byte(body), test.format)
				if got := test.content.Validate(check); len(got) != 0 {
					t.Errorf("valid body %q: got %v, want no findings", body, got)
				}
			}

			for _, body := range test.invalid {
				check.Document = doc.Parse([]byte(body), test.format)
				if got := test.content.Validate(check); len(got) == 0 || got[0].Severity != kind.Error {
					t.Errorf("invalid body %q: got %v, want an error", body, got)
				}
			}
		})
	}
}

func TestMessageLintPath(t *testing.T) {
	t.Parallel()

	for _, content := range []kind.Kind{kind.Commit(), kind.MergeCommit()} {
		if content.Lint.ValeSection != "COMMIT_EDITMSG" || content.Lint.Rumdl {
			t.Errorf("%s lint = %+v, want the COMMIT_EDITMSG path without Markdown linting", content.Name, content.Lint)
		}
	}

	if got := kind.DecisionRecord().Lint.ValeSection; got == "" || got == "COMMIT_EDITMSG" {
		t.Errorf("decision-record lint path = %q, want its own path", got)
	}
}

func TestNewRegistryFindsEveryKind(t *testing.T) {
	t.Parallel()

	registry, err := kind.NewRegistry()
	if err != nil {
		t.Fatalf("NewRegistry() error = %v", err)
	}

	for _, name := range []string{
		"commit", "merge-commit", "decision-record",
		"review-event", "review-verdict", "review-reply", "review-dismissal",
	} {
		got, err := registry.ForRef(ref.Ref{Kind: ref.KindName(name), Repo: ref.Repo{}, ID: "", Commit: "", Path: "", Number: 0})
		if err != nil || got.Name != name {
			t.Errorf("ForRef(%q) = %q, %v", name, got.Name, err)
		}
	}
}
