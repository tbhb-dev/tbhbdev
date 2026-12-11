// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package repofilter_test

import (
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/support/repofilter"
)

const (
	exampleA     = "example/a"
	pairScope    = "example/a,example/b"
	exampleScope = "example/*,!example/*-spike"
)

func TestAllows(t *testing.T) {
	t.Parallel()

	tests := []struct {
		list       string
		repository string
		want       bool
	}{
		{pairScope, exampleA, true},
		{pairScope, "example/b", true},
		{pairScope, "example/c", false},
		{exampleA, "Example/A", true},
		{exampleScope, "example/x", true},
		{exampleScope, "example/x-spike", false},
		{"!example/*-spike,example/*", "example/x-spike", false},
		{"example/*", "other/x", false},
		{exampleA, "example/ab", false},
		{"ex*/a", exampleA, true},
		{"ex*/a", "ex/ample/a", false},
	}

	for _, test := range tests {
		filter, err := repofilter.Parse(test.list)
		if err != nil {
			t.Fatalf("Parse(%q): %v", test.list, err)
		}

		if got := filter.Allows(test.repository); got != test.want {
			t.Errorf("Parse(%q).Allows(%q) = %v, want %v", test.list, test.repository, got, test.want)
		}
	}
}

func TestZeroFilterAllowsNothing(t *testing.T) {
	t.Parallel()

	var filter repofilter.Filter
	if filter.Allows(exampleA) {
		t.Error("zero Filter allowed a repository")
	}
}

func TestParseRejects(t *testing.T) {
	t.Parallel()

	for _, list := range []string{"", "example", "example/a,", "example/a,,example/b", "example/?", "!", "a/b/c"} {
		_, err := repofilter.Parse(list)
		if err == nil {
			t.Errorf("Parse(%q) succeeded", list)

			continue
		}

		if !strings.Contains(err.Error(), "repository pattern") {
			t.Errorf("Parse(%q) error %q does not quote the pattern", list, err)
		}
	}
}
