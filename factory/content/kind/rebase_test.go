// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package kind_test

import (
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/kind"
)

func TestRebaseCheckbox(t *testing.T) {
	t.Parallel()

	for _, testCase := range []struct {
		name, body  string
		wantFinding bool
	}{
		{"missing", "Details", true},
		{"duplicate", rebaseBefore + "\n- [ ] Rebase <!-- rebase-check -->", true},
		{"malformed", "* [ ] Rebase <!-- rebase-check -->", true},
		{"already checked", rebaseAfter, false},
	} {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			var subject kind.Subject

			subject.Document = doc.Parse([]byte(testCase.body), doc.Markdown)
			findings := kind.RebaseRequest(subject.Document).Validate(subject)

			if (len(findings) != 0) != testCase.wantFinding {
				t.Errorf("Validate() = %v, want finding: %t", findings, testCase.wantFinding)
			}
		})
	}
}
