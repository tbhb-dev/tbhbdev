// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind

import (
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"
)

var (
	reviewReplyMarker = regexp.MustCompile(`^<!-- tbhb-reply v1 review=[1-9][0-9]* -->$`)
	reviewMarkerStart = regexp.MustCompile(`(?i)<!--[\s\p{Z}]*tbhb-(?:review|reply)(?:[^\pL\pN_]|$)`)
)

// ReviewEvent describes a review draft that selects a GitHub review event.
func ReviewEvent() Kind {
	return reviewDraft("review-event", `{
	"$schema": "https://json-schema.org/draft/2020-12/schema",
	"type": "object",
	"additionalProperties": false,
	"required": ["pr", "commit_id", "event"],
	"properties": {
		"pr": {"type": "integer", "minimum": 1},
		"commit_id": {"type": "string", "pattern": "^[0-9a-fA-F]{40}$", "maxLength": 40},
		"event": {"enum": ["APPROVE", "REQUEST_CHANGES", "COMMENT"]}
	}
}`)
}

// ReviewVerdict describes a schema 2 review draft from a review run.
func ReviewVerdict() Kind {
	return reviewDraft("review-verdict", `{
	"$schema": "https://json-schema.org/draft/2020-12/schema",
	"type": "object",
	"additionalProperties": false,
	"required": ["schema", "repo", "pr", "head_sha", "tier", "verdict", "run"],
	"properties": {
		"schema": {"const": 2},
		"repo": {"type": "string", "pattern": "^[A-Za-z0-9-]+/[A-Za-z0-9_.-]+$"},
		"pr": {"type": "integer", "minimum": 1},
		"head_sha": {"type": "string", "pattern": "^[0-9a-f]{40}$", "maxLength": 40},
		"tier": {"enum": [0, 1, 2]},
		"verdict": {"enum": ["GO", "NO-GO"]},
		"event": {"enum": ["APPROVE", "REQUEST_CHANGES"]},
		"run": {
			"type": "object",
			"additionalProperties": false,
			"required": ["name", "provider", "model", "variant", "host"],
			"properties": {
				"name": {"type": "string", "pattern": "^\\S+$"},
				"provider": {"type": "string", "pattern": "^\\S+$"},
				"model": {"type": "string", "pattern": "^\\S+$"},
				"variant": {"enum": ["a", "b"]},
				"host": {
					"type": "string",
					"pattern": "^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+$"
				}
			}
		}
	},
	"if": {"properties": {"verdict": {"const": "GO"}}},
	"then": {"properties": {"event": {"const": "APPROVE"}}},
	"else": {"properties": {"event": {"const": "REQUEST_CHANGES"}}}
}`)
}

// ReviewReply describes a one-line reply followed by its review marker.
func ReviewReply() Kind {
	return Kind{
		Name:   "review-reply",
		Schema: nil,
		Lint:   LintProfile{ValePath: "", ValeSection: "", CSpell: false, Rumdl: false},
		Validate: func(subject Subject) []Finding {
			text, marker, _ := strings.Cut(string(subject.Document.Render()), "\n")
			text = strings.TrimSuffix(text, "\r")
			marker = strings.TrimSuffix(strings.TrimSuffix(marker, "\n"), "\r")

			if !oneReviewLine(text) || !reviewReplyMarker.MatchString(marker) {
				return []Finding{
					{Section: "", Message: "Write one reply line followed by the reply marker", Severity: Error},
				}
			}

			return nil
		},
	}
}

// ReviewDismissal describes a one-line reason for superseding a review.
func ReviewDismissal() Kind {
	const reasonLimit = 200

	return Kind{
		Name:   "review-dismissal",
		Schema: nil,
		Lint:   LintProfile{ValePath: "", ValeSection: "", CSpell: false, Rumdl: false},
		Validate: func(subject Subject) []Finding {
			reason := string(subject.Document.Render())
			if !oneReviewLine(reason) || utf8.RuneCountInString(reason) > reasonLimit {
				return []Finding{
					{Section: "", Message: "Write one line of at most 200 characters without markers", Severity: Error},
				}
			}

			return nil
		},
	}
}

func oneReviewLine(text string) bool {
	return text != "" && !strings.ContainsAny(text, "\n\r\v\f\x1c\x1d\x1e\u0085\u2028\u2029") &&
		!reviewMarkerStart.MatchString(text)
}

func reviewDraft(name, schema string) Kind {
	return Kind{
		Name:   name,
		Schema: []byte(schema),
		Lint: LintProfile{
			ValePath:    ".vale.ini",
			ValeSection: ".github/PULL_REQUEST_REVIEW_DRAFT.md",
			CSpell:      false,
			Rumdl:       false,
		},
		Validate: validateReviewDraft,
	}
}

func validateReviewDraft(subject Subject) []Finding {
	order := []string{"Summary", "Findings", "Suggestions", "Verification"}
	selected := subject.Selection.Titles
	previous := -1
	formatError := Finding{
		Section:  "",
		Message:  "Write nonempty Summary, optional Findings and Suggestions, then Verification sections",
		Severity: Error,
	}

	for _, section := range subject.Document.Sections() {
		title := section.Title()
		if len(selected) > 0 && !slices.Contains(selected, title) {
			continue
		}

		raw := string(section.Raw())
		if section.Level() == 0 && strings.TrimSpace(raw) == "" {
			continue
		}

		index := slices.Index(order, title)
		_, body, _ := strings.Cut(raw, "\n")

		if section.Level() != 2 || index <= previous || strings.TrimSpace(body) == "" ||
			(len(selected) == 0 && previous == -1 && index != 0) {
			return []Finding{formatError}
		}

		previous = index
	}

	if len(selected) == 0 && previous != len(order)-1 {
		return []Finding{formatError}
	}

	return nil
}
