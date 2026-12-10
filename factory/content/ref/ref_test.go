// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package ref_test

import (
	"errors"
	"slices"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/ref"
)

func TestParseRef(t *testing.T) {
	t.Parallel()

	repo := ref.Repo{Owner: "Octo", Name: "demo"}
	cases := map[string]struct {
		kind   ref.KindName
		id     string
		commit string
		path   string
		number int
	}{
		"Octo/demo":                     {ref.Repository, "", "", "", 0},
		"https://github.com/Octo/demo/": {ref.Repository, "", "", "", 0},
		"Octo/demo#7":                   {ref.Issue, "", "", "", 7},
		"issue:Octo/demo#7":             {ref.Issue, "", "", "", 7},
		"https://github.com/Octo/demo/issues/7#issuecomment-1": {ref.Issue, "", "", "", 7},
		"http://GITHUB.COM/Octo/demo/pull/5?tab=files":         {ref.Pull, "", "", "", 5},
		"https://github.com/Octo/demo/actions/runs/123/jobs/4": {ref.Run, "123", "", "", 0},
		"https://github.com/Octo/demo/commit/fa17a23":          {ref.Commit, "", "fa17a23", "", 0},
		"https://github.com/Octo/demo/blob/fa17a23/docs/A%20B.md": {
			ref.File, "", "fa17a23", "docs/A B.md", 0,
		},
	}

	for input, c := range cases {
		t.Run(input, func(t *testing.T) {
			t.Parallel()

			want := ref.Ref{Kind: c.kind, Repo: repo, Number: c.number, ID: c.id, Commit: c.commit, Path: c.path}

			got, err := ref.ParseRef(input)
			if err != nil || got != want {
				t.Errorf("ParseRef(%q) = %+v, %v, want %+v", input, got, err, want)
			}
		})
	}
}

func TestParseRefInvalid(t *testing.T) {
	t.Parallel()

	var zero ref.Ref

	for _, input := range []string{
		"", "#7", "Octo/demo#0", "Octo/demo#1x", "Octo/demo#99999999999999999999", "See Octo/demo#7",
		"https://example.com/Octo/demo/issues/7", "https://github.com@example.com/Octo/demo/issues/7",
		"https://example.com@github.com/Octo/demo/issues/7", "https://github.com/Octo/demo/issues/7/extra",
		"https://github.com/Octo/demo/pull/+7", "https://github.com/Octo/demo/actions/runs/0",
		"https://github.com/Octo/demo/commit/", "https://github.com/Octo/demo/blob/main",
		"https://github.com/Octo/demo/wiki", "https://github.com/Octo%2Fdemo/issues/7",
	} {
		t.Run(input, func(t *testing.T) {
			t.Parallel()

			got, err := ref.ParseRef(input)
			if !errors.Is(err, ref.ErrInvalidRef) || got != zero {
				t.Errorf("ParseRef(%q) = %+v, %v, want zero reference and ErrInvalidRef", input, got, err)
			}
		})
	}
}

func TestMentions(t *testing.T) {
	t.Parallel()

	octo := ref.Repo{Owner: "Octo", Name: "demo"}
	other := ref.Repo{Owner: "other", Name: "my_repo.go"}
	cases := map[string]struct {
		input string
		want  []ref.Repo
	}{
		"short reference": {"See (Octo/demo#7).", []ref.Repo{octo}},
		"links and duplicates": {
			"[pull](HTTPS://GITHUB.COM/Octo/demo/pull/5) and other/my_repo.go/actions/runs/123; Octo/demo/issues",
			[]ref.Repo{octo, other},
		},
		"decoded text": {
			"Octo&#47;demo&#35;7 and other%2Fmy_repo.go%2Fissues; keep %zz",
			[]ref.Repo{octo, other},
		},
		"adjacent links": {"Octo/demo#7,other/my_repo.go#8", []ref.Repo{octo, other}},
		"end boundaries": {"Octo/demo#7z Octo/demo#7é Octo/demo/pulls Octo/demo/actions.yml Octo/demo/issues-old", nil},
		"start boundaries": {
			"_Octo/demo#7 .Octo/demo#7 .-Octo/demo#7 éOcto/demo#7 /Octo/demo#7 https://example.com/Octo/demo/issues",
			nil,
		},
		"owner hyphen": {"-Octo/repo#7", []ref.Repo{{Owner: "-Octo", Name: "repo"}}},
		"plain paths":  {"Octo/demo other/my_repo.go Octo/demo/blob/main/file", nil},
	}

	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			if got := ref.Mentions(c.input); !slices.Equal(got, c.want) {
				t.Errorf("Mentions(%q) = %v, want %v", c.input, got, c.want)
			}
		})
	}
}
