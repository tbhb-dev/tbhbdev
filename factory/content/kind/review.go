// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind

import (
	"regexp"
	"strings"
	"unicode/utf8"
)

// dismissalLimit is the most characters a dismissal reason may hold.
const dismissalLimit = 200

const (
	eventSchema = `{"type":"object","required":["event"],` +
		`"properties":{"event":{"enum":["APPROVE","REQUEST_CHANGES","COMMENT"]}}}`
	verdictSchema = `{"type":"object","required":["verdict"],"properties":{"verdict":{"enum":["GO","NO-GO"]}}}`
	replySchema   = `{"type":"object","required":["review"],"properties":{"review":{"type":"integer","minimum":1}}}`
	dismissSchema = `{"type":"object","required":["reason"],` +
		`"properties":{"reason":{"type":"string","minLength":1,"maxLength":200}}}`
)

var (
	// markerSyntax matches the start of any review or reply marker, however spaced or cased.
	markerSyntax = regexp.MustCompile(`(?i)<!--\s*tbhb-(?:review|reply)\b`)
	// replyMarker matches the marker line that ends a reply.
	replyMarker = regexp.MustCompile(`^<!-- tbhb-reply v1 review=[1-9][0-9]* -->$`)
)

// ReviewEvent is the kind of a review posted as a GitHub review event. It
// lints as a review draft.
func ReviewEvent() Kind {
	return Kind{
		Name:     "review-event",
		Schema:   []byte(eventSchema),
		Validate: validateDraft,
		Lint:     draftProfile(),
	}
}

// ReviewVerdict is the kind of a review that carries a GO or NO-GO verdict.
// It lints as a review draft.
func ReviewVerdict() Kind {
	return Kind{
		Name:     "review-verdict",
		Schema:   []byte(verdictSchema),
		Validate: validateDraft,
		Lint:     draftProfile(),
	}
}

// ReviewReply is the kind of a reply to a review: one line of text followed
// by its marker. It skips Markdown lint.
func ReviewReply() Kind {
	return Kind{
		Name:     "review-reply",
		Schema:   []byte(replySchema),
		Validate: validateReply,
		Lint:     lineProfile(),
	}
}

// ReviewDismissal is the kind of a dismissal reason: one line of at most 200
// characters. It skips Markdown lint.
func ReviewDismissal() Kind {
	return Kind{
		Name:     "review-dismissal",
		Schema:   []byte(dismissSchema),
		Validate: validateDismissal,
		Lint:     lineProfile(),
	}
}

func draftProfile() LintProfile {
	return LintProfile{ValePath: ".vale.ini", ValeSection: "*.md", CSpell: true, Rumdl: true}
}

func lineProfile() LintProfile {
	return LintProfile{ValePath: ".vale.ini", ValeSection: "*.md", CSpell: true, Rumdl: false}
}

func refusal(message string) []Finding {
	return []Finding{{Section: "", Message: message, Severity: Error}}
}

// validateDraft requires a Summary and a Verification section and refuses a
// standalone Verdict section.
func validateDraft(subject Subject) []Finding {
	titles := make(map[string]bool)

	for _, section := range subject.Document.Sections() {
		titles[section.Title()] = true
	}

	switch {
	case titles["Verdict"]:
		return refusal("Rename Verdict to Summary and give the reasons for the review")
	case !titles["Summary"]:
		return refusal("Add a Summary section")
	case !titles["Verification"]:
		return refusal("Add a Verification section")
	}

	return nil
}

// lines returns the lines of a plain-text subject without the final newline.
func lines(subject Subject) []string {
	text := string(subject.Document.Render())

	return strings.Split(strings.TrimSuffix(text, "\n"), "\n")
}

func validateReply(subject Subject) []Finding {
	parts := lines(subject)
	if len(parts) != 2 || parts[0] == "" || !replyMarker.MatchString(parts[1]) {
		return refusal("A reply is one line of text and then its reply marker")
	}

	if markerSyntax.MatchString(parts[0]) {
		return refusal("Reply text must not contain markers")
	}

	return nil
}

func validateDismissal(subject Subject) []Finding {
	parts := lines(subject)
	if len(parts) != 1 || parts[0] == "" || utf8.RuneCountInString(parts[0]) > dismissalLimit ||
		markerSyntax.MatchString(parts[0]) {
		return refusal("A reason is one line of at most 200 characters without markers")
	}

	return nil
}
