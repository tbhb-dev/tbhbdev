// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind

import (
	"fmt"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

// dismissalLimit is the most characters a dismissal reason may hold.
const dismissalLimit = 200

const (
	valePath    = ".vale.ini"
	valeSection = ".github/PULL_REQUEST_REVIEW_DRAFT.md"

	// replyLines is the line count of a reply: its text and its marker.
	replyLines = 2

	replySchema = `{"type": "object", "required": ["review"], ` +
		`"properties": {"review": {"type": "integer", "minimum": 1}}}`
	dismissalSchema = `{"type": "string", "minLength": 1, "maxLength": 200, "pattern": "^[^\\r\\n]*$"}`

	summary      = "Summary"
	findings     = "Findings"
	suggestions  = "Suggestions"
	verification = "Verification"
)

var (
	// replyLine matches the visible line of a reply: the review ID, the first
	// eight characters of the review head, and the text.
	replyLine = regexp.MustCompile(`^Re review ([0-9]+) \(head [0-9a-f]{8}\): \S.*$`)
	// replyMarker matches the marker line that ends a reply.
	replyMarker = regexp.MustCompile(`^<!-- tbhb-reply v1 review=([0-9]+) -->$`)
	// markerSyntax matches the start of a review or reply marker in any case.
	markerSyntax = regexp.MustCompile(`(?i)<!--\s*tbhb-(?:review|reply)\b`)
)

// ReviewEvent is the kind of the GitHub review event a review posts as:
// approve, request changes, or comment. Its body is a review draft.
func ReviewEvent() Kind {
	return draftKind("review-event", `{"enum": ["APPROVE", "REQUEST_CHANGES", "COMMENT"]}`)
}

// ReviewVerdict is the kind of the verdict a review reaches: GO or NO-GO. Its
// body is a review draft.
func ReviewVerdict() Kind {
	return draftKind("review-verdict", `{"enum": ["GO", "NO-GO"]}`)
}

// ReviewReply is the kind of a reply to a review: one line of text and the
// marker that ties it to the review. It skips Markdown lint.
func ReviewReply() Kind {
	return lineKind("review-reply", replySchema, validateReviewReply)
}

// ReviewDismissal is the kind of the reason that supersedes a review: one
// line of at most 200 characters. It skips Markdown lint.
func ReviewDismissal() Kind {
	return lineKind("review-dismissal", dismissalSchema, validateReviewDismissal)
}

// draftKind returns a kind whose body lints as a review draft.
func draftKind(name, schema string) Kind {
	return newKind(name, schema, validateReviewDraft, LintProfile{
		ValePath: valePath, ValeSection: valeSection, CSpell: true, Rumdl: true,
	})
}

// lineKind returns a kind whose body is a single line, so it skips Markdown
// lint and the spelling check.
func lineKind(name, schema string, validate func(Subject) []Finding) Kind {
	return newKind(name, schema, validate, LintProfile{
		ValePath: valePath, ValeSection: valeSection, CSpell: false, Rumdl: false,
	})
}

func newKind(name, schema string, validate func(Subject) []Finding, lint LintProfile) Kind {
	return Kind{Name: name, Schema: []byte(schema), Validate: validate, Lint: lint}
}

// validateReviewDraft checks that the headed sections of a review draft come
// in an allowed order. The check covers the whole document, whatever the
// selection.
func validateReviewDraft(subject Subject) []Finding {
	var titles []string

	for _, section := range subject.Document.Sections() {
		if section.Level() > 0 {
			titles = append(titles, section.Title())
		}
	}

	orders := [][]string{
		{summary, verification},
		{summary, findings, verification},
		{summary, suggestions, verification},
		{summary, findings, suggestions, verification},
	}
	if slices.ContainsFunc(orders, func(order []string) bool { return slices.Equal(order, titles) }) {
		return nil
	}

	return []Finding{{
		Section:  "",
		Message:  "use Summary, optional Findings and Suggestions, then Verification",
		Severity: Error,
	}}
}

// validateReviewReply checks the visible line and the marker of a reply.
func validateReviewReply(subject Subject) []Finding {
	lines := strings.Split(strings.TrimSuffix(string(subject.Document.Render()), "\n"), "\n")
	if len(lines) != replyLines {
		return refuse("write one line of text and one marker line")
	}

	visible := replyLine.FindStringSubmatch(lines[0])
	if visible == nil {
		return refuse("start with Re review <id> (head <sha8>):")
	}

	if markerSyntax.MatchString(lines[0]) {
		return refuse("the reply text must not contain markers")
	}

	marker := replyMarker.FindStringSubmatch(lines[1])
	if marker == nil || marker[1] != visible[1] {
		return refuse(fmt.Sprintf("end with <!-- tbhb-reply v1 review=%s -->", visible[1]))
	}

	return nil
}

// validateReviewDismissal checks that a reason is one line of at most 200
// characters without markers.
func validateReviewDismissal(subject Subject) []Finding {
	reason := strings.TrimSuffix(string(subject.Document.Render()), "\n")

	if reason == "" || strings.ContainsAny(reason, "\r\n") ||
		utf8.RuneCountInString(reason) > dismissalLimit || markerSyntax.MatchString(reason) {
		return refuse("the reason must be one line of at most " + strconv.Itoa(dismissalLimit) +
			" characters without markers")
	}

	return nil
}

// refuse returns one error finding about the whole document.
func refuse(message string) []Finding {
	return []Finding{{Section: "", Message: message, Severity: Error}}
}
