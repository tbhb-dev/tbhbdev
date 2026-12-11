// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package serve

import (
	"context"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/repofilter"
)

type countingRecorder struct{ calls int }

func (c *countingRecorder) Record(context.Context, string, []byte) error {
	c.calls++

	return nil
}

func TestScopedRecorderDropsExcludedRepositories(t *testing.T) {
	t.Parallel()

	scope, err := repofilter.Parse("example/widgets")
	if err != nil {
		t.Fatal(err)
	}

	tests := []struct {
		name string
		body string
		want int
	}{
		{"allowed repository", `{"repository":{"full_name":"example/widgets"}}`, 1},
		{"excluded repository", `{"repository":{"full_name":"example/other"}}`, 0},
		{"no repository", `{"organization":{"login":"example"}}`, 1},
		{"unparseable body", `not json`, 1},
	}

	for _, test := range tests {
		next := new(countingRecorder)

		err = scopedRecorder{next: next, scope: scope}.Record(t.Context(), "workflow_job", []byte(test.body))
		if err != nil {
			t.Fatalf("%s: %v", test.name, err)
		}

		if next.calls != test.want {
			t.Errorf("%s: recorded %d times, want %d", test.name, next.calls, test.want)
		}
	}
}
