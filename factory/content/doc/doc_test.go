// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package doc_test

import (
	"bytes"
	"errors"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
)

const crlfDoc = "---\r\ntitle: A\r\n---\r\nintro\r\n# One\r\nbody\r\n## Two\r\nmore\r\n# Three\r\nlast"

func FuzzRenderParse(f *testing.F) {
	for _, seed := range []string{
		"", "\n", "\r\n", "# H", "---\n---\n", "+++\na = 1\n+++\n# H\n", "---\nunclosed\n# H\n",
		"```\n# not a heading\n```\n# H\n", "~~~\n# open\n", crlfDoc, "a\rb\r# c\r", "####### seven\n",
	} {
		f.Add([]byte(seed), true)
		f.Add([]byte(seed), false)
	}

	f.Fuzz(func(t *testing.T, input []byte, markdown bool) {
		format := doc.Text
		if markdown {
			format = doc.Markdown
		}

		parsed := doc.Parse(input, format)
		if got := parsed.Render(); !bytes.Equal(got, input) {
			t.Fatalf("Render(Parse(%q)) = %q", input, got)
		}
	})
}

func TestParseSections(t *testing.T) {
	t.Parallel()

	parsed := doc.Parse([]byte(crlfDoc), doc.Markdown)

	want := []struct {
		title string
		level int
	}{{"", 0}, {"One", 1}, {"Two", 2}, {"Three", 1}}

	sections := parsed.Sections()
	if len(sections) != len(want) {
		t.Fatalf("got %d sections, want %d", len(sections), len(want))
	}

	for i, w := range want {
		if sections[i].Level() != w.level || sections[i].Title() != w.title {
			t.Errorf("section %d = %d %q, want %d %q", i, sections[i].Level(), sections[i].Title(), w.level, w.title)
		}
	}

	if got := string(parsed.FrontMatter()); got != "title: A\r\n" {
		t.Errorf("FrontMatter() = %q", got)
	}
}

func TestParseHeadingRules(t *testing.T) {
	t.Parallel()

	cases := map[string]struct {
		in       string
		sections int
		format   doc.Format
	}{
		"fence hides headings":    {"```\n# a\n```\n# b\n", 2, doc.Markdown},
		"tilde fence":             {"~~~\n# a\n~~~\n", 1, doc.Markdown},
		"no space after hashes":   {"#a\n", 1, doc.Markdown},
		"closing hashes trimmed":  {"## t ##\n# u\n", 2, doc.Markdown},
		"empty input":             {"", 0, doc.Markdown},
		"text is one section":     {"# a\n# b\n", 1, doc.Text},
		"unclosed front matter":   {"---\n# a\n", 2, doc.Markdown},
		"front matter only":       {"+++\nx = 1\n+++\n", 0, doc.Markdown},
		"indented code not title": {"    # a\n", 1, doc.Markdown},
	}

	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			if got := len(doc.Parse([]byte(c.in), c.format).Sections()); got != c.sections {
				t.Errorf("Parse(%q) has %d sections, want %d", c.in, got, c.sections)
			}
		})
	}

	if got := doc.Parse([]byte("## t ##\n"), doc.Markdown).Sections()[0].Title(); got != "t" {
		t.Errorf("Title() = %q, want t", got)
	}

	if doc.Parse([]byte("# a\n"), doc.Markdown).FrontMatter() != nil {
		t.Error("FrontMatter() is not nil without front matter")
	}
}

func TestPatchChangesOnlyThatSection(t *testing.T) {
	t.Parallel()

	parsed := doc.Parse([]byte(crlfDoc), doc.Markdown)
	before := parsed.Sections()

	err := parsed.Patch(2, []byte("## Two\r\nchanged\r\n"))
	if err != nil {
		t.Fatal(err)
	}

	const want = "---\r\ntitle: A\r\n---\r\nintro\r\n# One\r\nbody\r\n## Two\r\nchanged\r\n# Three\r\nlast"
	if got := string(parsed.Render()); got != want {
		t.Fatalf("Render() = %q, want %q", got, want)
	}

	after := parsed.Sections()
	for i := range before {
		if same := bytes.Equal(before[i].Raw(), after[i].Raw()); same == (i == 2) {
			t.Errorf("section %d changed = %v", i, !same)
		}
	}
}

func TestPatchOutOfRange(t *testing.T) {
	t.Parallel()

	parsed := doc.Parse([]byte("# a\n"), doc.Markdown)
	for _, i := range []int{-1, 1} {
		err := parsed.Patch(i, nil)
		if !errors.Is(err, doc.ErrSectionRange) {
			t.Errorf("Patch(%d) = %v, want ErrSectionRange", i, err)
		}
	}
}
