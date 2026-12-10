// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package edit_test

import (
	"errors"
	"fmt"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
	"go.tbhb.dev/tbhbdev/factory/content/edit"
)

const (
	crlfDoc = "---\r\ntitle: A\r\n---\r\n# Head\r\nintro\r\n## One\r\nbody\r\n\r\n" +
		"## Two\r\nmore\r\n\r\n## Three\r\nlast\r\n"
	record = "```json tbhbdev-record\n{\"version\": 1, \"values\": {\"a\": 1, \"b\": 2}}\n```\n"
)

var errNil = errors.New("apply returned no document")

func apply(t *testing.T, input string, patch edit.Patch) (string, error) {
	t.Helper()

	got, err := edit.Apply(doc.Parse([]byte(input), doc.Markdown), patch)
	if err != nil {
		return "", fmt.Errorf("apply: %w", err)
	}

	if got == nil {
		return "", errNil
	}

	return string(got.Render()), nil
}

func TestApply(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name  string
		input string
		patch func(*edit.Patch)
		want  string
	}{
		{
			"replace keeps other sections byte for byte", crlfDoc,
			func(p *edit.Patch) {
				p.Sections = []edit.SectionEdit{{Heading: "tWo", Text: "new\nlines\n", Delete: false}}
			},
			"---\r\ntitle: A\r\n---\r\n# Head\r\nintro\r\n## One\r\nbody\r\n\r\n" +
				"## Two\r\n\r\nnew\nlines\r\n\r\n## Three\r\nlast\r\n",
		},
		{
			"append and delete", crlfDoc,
			func(p *edit.Patch) {
				p.Sections = []edit.SectionEdit{
					{Heading: "Four", Text: "tail", Delete: false},
					{Heading: "ONE", Text: "", Delete: true},
					{Heading: "missing", Text: "", Delete: true},
				}
			},
			"---\r\ntitle: A\r\n---\r\n# Head\r\nintro\r\n## Two\r\nmore\r\n\r\n" +
				"## Three\r\nlast\r\n## Four\r\n\r\ntail\r\n",
		},
		{
			"rename title", "# Old\r\ntext\r\n",
			func(p *edit.Patch) { p.Title = new("New") }, "# New\r\ntext\r\n",
		},
		{
			"insert title", "text\n",
			func(p *edit.Patch) { p.Title = new("New") }, "# New\n\ntext\n",
		},
		{
			"replace body", "---\na: 1\n---\nold\n",
			func(p *edit.Patch) { p.Body = new("fresh\n") }, "---\na: 1\n---\nfresh\n",
		},
		{
			"replace section keeps record", "## A\ntext\n\n" + record,
			func(p *edit.Patch) { p.Sections = []edit.SectionEdit{{Heading: "A", Text: "new", Delete: false}} },
			"## A\n\nnew\n\n" + record,
		},
		{
			"clear on missing record", "## A\ntext\n",
			func(p *edit.Patch) { p.Record = &edit.RecordEdit{Set: nil, Clear: []string{"a"}} }, "## A\ntext\n",
		},
		{
			"meta set and add", "---\r\ntitle: A\r\n---\r\nx\r\n",
			func(p *edit.Patch) { p.Meta = map[string]string{"title": "B", "type": "task"} },
			"---\r\ntitle: B\r\ntype: task\r\n---\r\nx\r\n",
		},
		{
			"meta creates front matter", "x\n",
			func(p *edit.Patch) { p.Meta = map[string]string{"a": "1"} }, "---\na: 1\n---\nx\n",
		},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			var patch edit.Patch
			test.patch(&patch)

			got, err := apply(t, test.input, patch)
			if err != nil || got != test.want {
				t.Errorf("Apply() = %q, %v, want %q", got, err, test.want)
			}
		})
	}
}

func TestRecordSetAndClear(t *testing.T) {
	t.Parallel()

	var patch edit.Patch

	patch.Record = &edit.RecordEdit{Set: map[string]any{"c": "x"}, Clear: []string{"a"}}

	got, err := apply(t, "## A\ntext\n\n"+record, patch)
	if err != nil {
		t.Fatal(err)
	}

	_, values, err := doc.SplitRecord(got)
	if err != nil || len(values) != 2 || values["c"] != "x" || values["b"] == nil {
		t.Errorf("record = %v, %v", values, err)
	}
}

func TestMetaNeedsYAMLFrontMatter(t *testing.T) {
	t.Parallel()

	var patch edit.Patch

	patch.Meta = map[string]string{"a": "2"}

	_, err := apply(t, "+++\na = 1\n+++\n", patch)
	if !errors.Is(err, edit.ErrMetaDelimiter) {
		t.Errorf("TOML front matter error = %v", err)
	}
}
