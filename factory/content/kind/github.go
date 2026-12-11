// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind

import (
	"bytes"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/content/ref"
)

const valeConfig = ".vale.ini"

// PR describes a pull request draft whose title is its first heading.
func PR() Kind {
	return titledDraft(ref.Pull)
}

// Issue describes an issue draft whose title is its first heading.
func Issue() Kind {
	return titledDraft(ref.Issue)
}

// PRComment describes a comment in a pull request's conversation.
func PRComment() Kind {
	return commentDraft("pr-comment")
}

// ReviewComment describes an inline pull request review comment.
func ReviewComment() Kind {
	return commentDraft("review-comment")
}

// IssueComment describes a comment on an issue.
func IssueComment() Kind {
	return commentDraft("issue-comment")
}

// Release describes the draft of a release of tag: the first heading is the tag and the notes
// beneath it name the version, which is the tag without its leading "v".
func Release(tag string) Kind {
	entry := titledDraft(ref.Release)

	validateTitled := entry.Validate
	entry.Validate = func(subject Subject) []Finding {
		if findings := validateTitled(subject); len(findings) != 0 {
			return findings
		}

		var notes []byte

		for _, section := range subject.Document.Sections() {
			switch {
			case section.Level() == 1 && section.Title() != tag:
				return []Finding{{Section: section.Title(), Message: "the title must be " + tag, Severity: Error}}
			case section.Level() == 1:
				_, rest, _ := bytes.Cut(section.Raw(), []byte("\n"))
				notes = append(notes, rest...)
			default:
				notes = append(notes, section.Raw()...)
			}
		}

		if !bytes.Contains(notes, []byte(strings.TrimPrefix(tag, "v"))) {
			return []Finding{{Section: "", Message: "the notes must name the version", Severity: Error}}
		}

		return nil
	}

	return entry
}

func titledDraft(name ref.KindName) Kind {
	return Kind{
		Name:   string(name),
		Schema: nil,
		Lint: LintProfile{
			ValePath:    valeConfig,
			ValeSection: ".github/PULL_REQUEST_DRAFT.md",
			CSpell:      true,
			Rumdl:       true,
		},
		Validate: func(subject Subject) []Finding {
			hasTitle := false

			for _, section := range subject.Document.Sections() {
				switch {
				case section.Level() == 1 && hasTitle:
					return []Finding{{Section: section.Title(), Message: "only one H1 is allowed", Severity: Error}}
				case section.Level() == 1 && section.Title() != "":
					hasTitle = true
				case !hasTitle && len(bytes.TrimSpace(section.Raw())) > 0:
					return []Finding{{Section: "", Message: "the draft must start with an H1 title", Severity: Error}}
				}
			}

			if !hasTitle {
				return []Finding{{Section: "", Message: "the draft must start with an H1 title", Severity: Error}}
			}

			return nil
		},
	}
}

func commentDraft(name string) Kind {
	return Kind{
		Name:   name,
		Schema: nil,
		Lint: LintProfile{
			ValePath:    valeConfig,
			ValeSection: ".github/PULL_REQUEST_REVIEW_DRAFT.md",
			CSpell:      false,
			Rumdl:       false,
		},
		Validate: func(subject Subject) []Finding {
			for _, section := range subject.Document.Sections() {
				if len(bytes.TrimSpace(section.Raw())) > 0 {
					return nil
				}
			}

			return []Finding{{Section: "", Message: "the comment body is empty", Severity: Error}}
		},
	}
}
