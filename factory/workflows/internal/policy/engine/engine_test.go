// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package engine_test

import (
	"testing"

	"go.tbhb.dev/tbhbdev/factory/workflows/internal/policy/engine"
)

func TestAdmitPR(t *testing.T) {
	t.Parallel()

	policies, loadErr := engine.Load(engine.Embedded)
	if loadErr != nil {
		t.Fatal(loadErr)
	}

	const (
		renovate = "tbhb-dev-renovate[bot]"
		human    = "octocat"
	)

	for _, testCase := range []struct {
		name   string
		author string
		share  int
		bot    bool
		skip   bool
		want   bool
	}{
		{"Renovate at zero human share", renovate, 0, true, false, true},
		{"other bot at full human share", "another[bot]", 100, true, false, false},
		{"human at zero share", human, 0, false, false, false},
		{"human on the share boundary", human, 20, false, false, false},
		{"human inside the share", human, 21, false, false, true},
		{"human with skip_workflow", human, 100, false, true, false},
		{"Renovate with skip_workflow", renovate, 0, true, true, false},
	} {
		t.Run(testCase.name, func(t *testing.T) {
			t.Parallel()

			got, err := policies.Decide(engine.Admission{
				Repo:         "example/widgets",
				Number:       42,
				Author:       testCase.author,
				IsBot:        testCase.bot,
				SkipWorkflow: testCase.skip,
				HumanShare:   testCase.share,
			})
			if err != nil || got != testCase.want {
				t.Fatalf("Decide = (%t, %v), want (%t, nil)", got, err, testCase.want)
			}
		})
	}
}
