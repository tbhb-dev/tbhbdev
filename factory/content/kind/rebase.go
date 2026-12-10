// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind

import (
	"strings"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
)

// RebaseRequest checks a proposed body against the original pull request
// body. It permits only ticking the single marked checkbox. A body with an
// already checked box may be left as it is.
func RebaseRequest(original *doc.Document) Kind {
	const (
		marker    = "<!-- rebase-check -->"
		unchecked = "- [ ]"
		checked   = "- [x]"
	)

	expected := string(original.Render())
	mark := strings.Index(expected, marker)
	problem := "missing rebase checkbox"

	if mark >= 0 {
		start := strings.LastIndexAny(expected[:mark], "\r\n") + 1
		end := len(expected)

		if newline := strings.IndexAny(expected[mark:], "\r\n"); newline >= 0 {
			end = mark + newline
		}

		line := expected[start:end]
		box := strings.TrimLeft(line, " \t")

		switch {
		case strings.Contains(expected[end:], marker):
			problem = "multiple rebase checkbox lines"
		case strings.HasPrefix(box, unchecked):
			pos := end - len(box)
			expected = expected[:pos] + checked + expected[pos+len(unchecked):]
			problem = ""
		case strings.HasPrefix(box, checked):
			problem = ""
		default:
			problem = "malformed rebase checkbox"
		}
	}

	return Kind{
		Name:   "rebase-request",
		Schema: nil,
		Lint:   LintProfile{ValePath: "", ValeSection: "", CSpell: false, Rumdl: false},
		Validate: func(subject Subject) []Finding {
			if problem != "" {
				return []Finding{{Section: "", Message: problem, Severity: Error}}
			}

			if string(subject.Document.Render()) != expected {
				return []Finding{{Section: "", Message: "only the rebase checkbox may change", Severity: Error}}
			}

			return nil
		},
	}
}
