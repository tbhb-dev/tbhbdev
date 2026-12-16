// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package ids_test

import (
	"encoding/json"
	"os"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/ids"
)

type buildBranchFixture struct {
	Name     string `json:"name"`
	Branch   string `json:"branch"`
	BuildKey string `json:"buildKey"`
	Issue    string `json:"issue"`
	K        int    `json:"k"`
	OK       bool   `json:"ok"`
}

func TestParseBuildBranchSharedFixtures(t *testing.T) {
	t.Parallel()

	raw, err := os.ReadFile("testdata/build_branches.json")
	if err != nil {
		t.Fatal(err)
	}

	var fixtures []buildBranchFixture

	err = json.Unmarshal(raw, &fixtures)
	if err != nil {
		t.Fatal(err)
	}

	if len(fixtures) == 0 {
		t.Fatal("shared fixture table is empty")
	}

	hasIncumbent := false

	for _, fixture := range fixtures {
		if fixture.Branch == "agent/tbhbdev-gh3000tb-ac49" && !fixture.OK {
			hasIncumbent = true
		}

		t.Run(fixture.Name, func(t *testing.T) {
			t.Parallel()

			got, ok := ids.ParseBuildBranch(fixture.Branch)
			want := ids.BuildBranch{Issue: fixture.Issue, K: fixture.K}

			if ok != fixture.OK || got != want {
				t.Fatalf("ParseBuildBranch(%q) = (%+v, %v), want (%+v, %v)", fixture.Branch, got, ok, want, fixture.OK)
			}
		})
	}

	if !hasIncumbent {
		t.Fatal("shared fixture table missing incumbent branch agent/tbhbdev-gh3000tb-ac49")
	}
}
