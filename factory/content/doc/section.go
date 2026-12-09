// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package doc

import (
	"bytes"
	"strings"
)

// maxIndent is the most leading spaces a heading or fence line may have.
const maxIndent = 3

// Section is a run of lines: an optional heading line and the lines under it.
// Text before the first heading of a Markdown body is a section without a
// heading.
type Section struct {
	raw []byte
}

// Raw returns the section bytes as parsed or patched.
func (s Section) Raw() []byte {
	return bytes.Clone(s.raw)
}

// Level returns the heading level from 1 to 6, or 0 when the section does not
// start with a heading.
func (s Section) Level() int {
	level, _ := heading(nextLine(s.raw))

	return level
}

// Title returns the heading text without markers, or "" when the section does
// not start with a heading.
func (s Section) Title() string {
	_, title := heading(nextLine(s.raw))

	return title
}

// splitFrontMatter returns the front matter block with its delimiters, the
// text between them, and the rest. Front matter opens on the first line with "---" or "+++" and
// closes on the next line holding the same delimiter.
func splitFrontMatter(data []byte) ([]byte, []byte, []byte) {
	first := nextLine(data)

	delim := strings.TrimRight(string(first), "\r\n")
	if delim != "---" && delim != "+++" {
		return nil, nil, data
	}

	pos := len(first)
	for pos < len(data) {
		line := nextLine(data[pos:])
		pos += len(line)

		if strings.TrimRight(string(line), "\r\n") == delim {
			return data[:pos:pos], data[len(first) : pos-len(line)], data[pos:]
		}
	}

	return nil, nil, data
}

// splitSections cuts a Markdown body before every heading line that is not
// inside a fenced code block.
func splitSections(body []byte) []Section {
	var (
		sections []Section
		fence    string
		start    int
	)

	for pos := 0; pos < len(body); {
		line := nextLine(body[pos:])

		if marker := fenceMarker(line); fence == "" && marker != "" {
			fence = marker
		} else if fence != "" && closesFence(line, fence) {
			fence = ""
		} else if level, _ := heading(line); fence == "" && level > 0 && pos > start {
			sections = append(sections, Section{raw: body[start:pos:pos]})
			start = pos
		}

		pos += len(line)
	}

	if start < len(body) {
		sections = append(sections, Section{raw: body[start:len(body):len(body)]})
	}

	return sections
}

// nextLine returns the first line of data with its line ending.
func nextLine(data []byte) []byte {
	i := bytes.IndexByte(data, '\n')
	if i < 0 {
		return data
	}

	return data[:i+1]
}

// content returns line without its line ending and up to three leading
// spaces. A line indented further is not a heading or a fence.
func content(line []byte) (string, bool) {
	text := strings.TrimRight(string(line), "\r\n")
	trimmed := strings.TrimLeft(text, " ")

	return trimmed, len(text)-len(trimmed) <= maxIndent
}

// heading parses an ATX heading line: one to six "#" and then a space, a tab
// or the end of the line.
func heading(line []byte) (int, string) {
	text, ok := content(line)
	if !ok {
		return 0, ""
	}

	level := len(text) - len(strings.TrimLeft(text, "#"))
	if level < 1 || level > 6 {
		return 0, ""
	}

	rest := text[level:]
	if rest != "" && rest[0] != ' ' && rest[0] != '\t' {
		return 0, ""
	}

	rest = strings.TrimSpace(rest)
	if closed := strings.TrimRight(rest, "#"); closed == "" || strings.HasSuffix(closed, " ") {
		rest = strings.TrimSpace(closed)
	}

	return level, rest
}

// fenceMarker returns the opening run of "`" or "~" (three or more) when the
// line opens a fenced code block, or "".
func fenceMarker(line []byte) string {
	text, ok := content(line)
	if !ok || text == "" || (text[0] != '`' && text[0] != '~') {
		return ""
	}

	char := text[:1]
	run := text[:len(text)-len(strings.TrimLeft(text, char))]

	if len(run) < 3 || (char == "`" && strings.Contains(text[len(run):], "`")) {
		return ""
	}

	return run
}

// closesFence reports whether line closes a block opened by marker: a run of
// the same character, at least as long, and nothing else.
func closesFence(line []byte, marker string) bool {
	text, ok := content(line)
	text = strings.TrimRight(text, " \t")

	return ok && len(text) >= len(marker) && strings.Trim(text, marker[:1]) == ""
}
