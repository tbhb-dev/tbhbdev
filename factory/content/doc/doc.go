// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package doc parses and renders Markdown and plain-text documents without
// changing a byte that nobody edited.
//
// A document is optional front matter followed by sections. Every part keeps
// the bytes it was parsed from, line endings included, so Render(Parse(b))
// returns b for every input and a patch to one section leaves the others
// untouched.
package doc

import (
	"bytes"
	"errors"
	"slices"
)

// Format selects how a body is split into sections.
type Format int

const (
	// Markdown splits the body at ATX headings outside fenced code blocks.
	Markdown Format = iota
	// Text keeps the whole body as one section.
	Text
)

// ErrSectionRange reports a section index outside the document.
var ErrSectionRange = errors.New("doc: section index out of range")

// Document is a parsed document.
type Document struct {
	front    []byte // delimiters included
	inner    []byte // front without its delimiter lines
	sections []Section
}

// Parse splits b into front matter and sections. It never fails: any byte
// sequence is a document.
func Parse(b []byte, format Format) *Document {
	front, inner, body := splitFrontMatter(b)
	parsed := &Document{front: front, inner: inner, sections: nil}

	if format == Text {
		if len(body) > 0 {
			parsed.sections = []Section{{raw: body}}
		}

		return parsed
	}

	parsed.sections = splitSections(body)

	return parsed
}

// Render returns the document bytes: the front matter followed by each
// section in order.
func (d *Document) Render() []byte {
	n := len(d.front)
	for _, s := range d.sections {
		n += len(s.raw)
	}

	out := make([]byte, 0, n)

	out = append(out, d.front...)
	for _, s := range d.sections {
		out = append(out, s.raw...)
	}

	return out
}

// FrontMatter returns the text between the front matter delimiters, or nil
// when the document has none.
func (d *Document) FrontMatter() []byte {
	return slices.Clone(d.inner)
}

// Sections returns the sections in document order.
func (d *Document) Sections() []Section {
	return slices.Clone(d.sections)
}

// Patch replaces the bytes of section i with raw. Raw is stored as given, so
// it should end with the line ending the next section expects.
func (d *Document) Patch(i int, raw []byte) error {
	if i < 0 || i >= len(d.sections) {
		return ErrSectionRange
	}

	d.sections[i] = Section{raw: bytes.Clone(raw)}

	return nil
}
