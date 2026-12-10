// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind

import "strings"

// DecisionRecord describes a decision record: a document that opens with one
// H1 title and has no other H1.
func DecisionRecord() Kind {
	return Kind{
		Name:   "decision-record",
		Schema: nil,
		Lint:   LintProfile{ValePath: ".vale.ini", ValeSection: "DECISION_RECORD.md", CSpell: true, Rumdl: true},
		Validate: func(subject Subject) []Finding {
			titles, opens := 0, false

			for _, section := range subject.Document.Sections() {
				if section.Level() == 0 && strings.TrimSpace(string(section.Raw())) == "" {
					continue
				}

				if section.Level() == 1 {
					opens = opens || titles == 0 && section.Title() != ""
					titles++
				} else if titles == 0 {
					break
				}
			}

			if titles == 1 && opens {
				return nil
			}

			return []Finding{
				{Section: "", Message: "Open the record with one H1 title and use no other H1", Severity: Error},
			}
		},
	}
}
