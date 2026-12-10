// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package ref_test

import (
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/ref"
)

func TestMentions(t *testing.T) {
	t.Parallel()

	orgRepo := ref.Repo{Owner: "Org", Name: "Repo"}
	otherTool := ref.Repo{Owner: "other", Name: "tool"}

	for _, test := range []struct {
		name string
		text string
		want []ref.Repo
	}{
		{"bare reference", "See Org/Repo#12.", []ref.Repo{orgRepo}},
		{"GitHub URL", "(https://GITHUB.COM/Org/Repo/pull/12)", []ref.Repo{orgRepo}},
		{"paths", "Org/Repo/issues and other/tool/actions/runs/1", []ref.Repo{orgRepo, otherTool}},
		{"order and repeats", "Org/Repo#12 other/tool#3 org/repo#20", []ref.Repo{orgRepo, otherTool}},
		{"overlap after a match", "Org/Repo#12/other#13", []ref.Repo{orgRepo}},
		{"overlap after a refusal", "/ignored/repo#12/other#13", []ref.Repo{{Owner: "12", Name: "other"}}},
		{"leading boundary", "_Org/Repo#12 /Org/Repo#12 .Org/Repo#12 éOrg/Repo#12", nil},
		{"trailing boundary", "Org/Repo#12x other/tool/pulls Org/Repo/issues-old Org/Repo/actions.json", nil},
		{"no reference", "Some ordinary prose, with Org/Repo and #12 mentioned independently.", nil},
	} {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			if got := ref.Mentions([]byte(test.text)); !slices.Equal(got, test.want) {
				t.Errorf("Mentions(%q) = %v, want %v", test.text, got, test.want)
			}
		})
	}
}

func TestParseRef(t *testing.T) {
	t.Parallel()

	for _, test := range []struct {
		text string
		kind ref.KindName
	}{
		{"Org/Repo#12", ref.Issue},
		{"https://github.com/Org/Repo/issues/12", ref.Issue},
		{"https://github.com/Org/Repo/pull/12/", ref.PR},
		{"https://example.com/Org/Repo/issues/12", ""},
		{"https://github.com/Org/Repo/actions/12", ""},
		{"https://github.com/Org/Repo#12", ""},
		{"Org/Repo/pull/12", ""},
		{"Org/Repo#0", ""},
		{"Org/Repo#999999999999999999999999999999", ""},
	} {
		t.Run(test.text, func(t *testing.T) {
			t.Parallel()

			got, err := ref.ParseRef(test.text)
			if test.kind == "" {
				if err == nil {
					t.Errorf("ParseRef(%q) accepted invalid input", test.text)
				}

				return
			}

			if err != nil || got.Kind != test.kind || got.Number != 12 || got.Repo.String() != "Org/Repo" {
				t.Errorf("ParseRef(%q) = %+v, %v", test.text, got, err)
			}
		})
	}
}
