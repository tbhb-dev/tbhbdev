// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package edit applies a Patch to a doc.Document. Sections the patch does not
// name keep their bytes, line endings included.
package edit

import (
	"bytes"
	"errors"
	"fmt"
	"maps"
	"slices"
	"strings"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
)

// ErrMetaDelimiter reports front matter that Meta cannot edit: only "---"
// blocks of "key: value" lines are supported.
var ErrMetaDelimiter = errors.New("edit: meta needs front matter delimited by ---")

// Patch is a set of edits to one document. A nil or empty field changes
// nothing.
type Patch struct {
	// Title sets the text of the first level-1 heading, or adds one.
	Title *string
	// Body replaces everything after the front matter. Later edits apply to it.
	Body *string
	// Record sets or clears values of the final record block.
	Record *RecordEdit
	// Meta sets "key: value" lines in the front matter.
	Meta map[string]string
	// Sections edits sections by heading, in order.
	Sections []SectionEdit
}

// SectionEdit replaces or deletes the first section whose heading matches,
// ignoring case. A replace of a missing heading appends a level-2 section.
type SectionEdit struct {
	Heading string
	Text    string
	Delete  bool
}

// RecordEdit sets values in the record, then clears keys.
type RecordEdit struct {
	Set   map[string]any
	Clear []string
}

// Apply returns a new document with the patch applied. d is not changed.
func Apply(d *doc.Document, patch Patch) (*doc.Document, error) {
	front := frontOf(d)
	body := d.Render()[len(front):]

	if patch.Body != nil {
		body = []byte(*patch.Body)
	}

	front, err := setMeta(front, patch.Meta)
	if err != nil {
		return nil, err
	}

	prose, values, err := doc.SplitRecord(string(body))
	if err != nil {
		return nil, fmt.Errorf("edit: %w", err)
	}

	tail := body[len(prose):]
	edited := doc.Parse([]byte(prose), doc.Markdown)

	if patch.Title != nil {
		edited = setTitle(edited, *patch.Title)
	}

	for _, e := range patch.Sections {
		edited = editSection(edited, e)
	}

	text := string(edited.Render())
	if len(tail) > 0 && text != prose && !strings.HasSuffix(strings.ReplaceAll(text, "\r", ""), "\n\n") {
		text += lineEnding([]byte(text))
	}

	if patch.Record != nil {
		text, err = setRecord(text, values, *patch.Record)
		if err != nil {
			return nil, err
		}

		tail = nil
	}

	return doc.Parse(slices.Concat(front, []byte(text), tail), doc.Markdown), nil
}

// setRecord renders prose with the edited record. A document without a record
// gets one only when the edit leaves values behind.
func setRecord(prose string, values map[string]any, change RecordEdit) (string, error) {
	record := maps.Clone(values)
	if record == nil {
		record = map[string]any{}
	}

	maps.Copy(record, change.Set)

	for _, key := range change.Clear {
		delete(record, key)
	}

	if values == nil && len(record) == 0 {
		return prose, nil
	}

	rendered, err := doc.RenderBody(prose, record)
	if err != nil {
		return "", fmt.Errorf("edit: %w", err)
	}

	return rendered, nil
}

// frontOf returns the front matter bytes, delimiters included.
func frontOf(d *doc.Document) []byte {
	rendered := d.Render()
	size := len(rendered)

	for _, s := range d.Sections() {
		size -= len(s.Raw())
	}

	return rendered[:size]
}

// rebuild parses front matter and section bytes back into a document.
func rebuild(front []byte, raws [][]byte) *doc.Document {
	return doc.Parse(slices.Concat(front, bytes.Join(raws, nil)), doc.Markdown)
}

func rawsOf(d *doc.Document) [][]byte {
	sections := d.Sections()
	raws := make([][]byte, len(sections))

	for i, s := range sections {
		raws[i] = s.Raw()
	}

	return raws
}

// lineEnding returns "\r\n" when b holds one, else "\n".
func lineEnding(b []byte) string {
	if bytes.Contains(b, []byte("\r\n")) {
		return "\r\n"
	}

	return "\n"
}

// splitLine splits raw into its first line without ending, that ending, and
// the rest.
func splitLine(raw []byte) ([]byte, []byte, []byte) {
	end := len(raw)
	if i := bytes.IndexByte(raw, '\n'); i >= 0 {
		end = i + 1
	}

	line := bytes.TrimRight(raw[:end], "\r\n")

	return line, raw[len(line):end], raw[end:]
}

func setTitle(d *doc.Document, title string) *doc.Document {
	front, raws := frontOf(d), rawsOf(d)

	for i, s := range d.Sections() {
		if s.Level() == 1 {
			_, ending, rest := splitLine(raws[i])
			raws[i] = slices.Concat([]byte("# "+title), ending, rest)

			return rebuild(front, raws)
		}
	}

	ending := "\n"
	if len(raws) > 0 {
		ending = lineEnding(raws[0])
	}

	return rebuild(front, slices.Insert(raws, 0, []byte("# "+title+ending+ending)))
}

func editSection(d *doc.Document, change SectionEdit) *doc.Document {
	front, raws := frontOf(d), rawsOf(d)
	heading := strings.TrimSpace(change.Heading)

	idx := slices.IndexFunc(d.Sections(), func(s doc.Section) bool {
		return s.Level() > 0 && strings.EqualFold(s.Title(), heading)
	})
	text := strings.Trim(change.Text, "\r\n")

	switch {
	case change.Delete && idx >= 0:
		raws = slices.Delete(raws, idx, idx+1)
	case change.Delete:
	case idx >= 0:
		line, _, _ := splitLine(raws[idx])
		ending := lineEnding(raws[idx])
		raws[idx] = slices.Concat(line, []byte(ending+ending+text+ending))

		if idx < len(raws)-1 {
			raws[idx] = append(raws[idx], ending...)
		}
	default:
		ending := "\n"

		if last := len(raws) - 1; last >= 0 {
			ending = lineEnding(raws[last])
			if !bytes.HasSuffix(raws[last], []byte("\n")) {
				raws[last] = append(raws[last], ending...)
			}
		}

		raws = append(raws, []byte("## "+heading+ending+ending+text+ending))
	}

	return rebuild(front, raws)
}

// setMeta sets each key as a "key: value" line of the front matter, adding the
// block when the document has none.
func setMeta(front []byte, meta map[string]string) ([]byte, error) {
	if len(meta) == 0 {
		return front, nil
	}

	if len(front) == 0 {
		front = []byte("---\n---\n")
	}

	lines := strings.SplitAfter(string(front), "\n")
	lines = lines[:len(lines)-1]
	ending := lineEnding(front)

	if !strings.HasPrefix(lines[0], "---") {
		return nil, ErrMetaDelimiter
	}

	for _, key := range slices.Sorted(maps.Keys(meta)) {
		line := key + ": " + meta[key] + ending
		last := len(lines) - 1

		if i := slices.IndexFunc(lines[1:last], func(l string) bool { return strings.HasPrefix(l, key+":") }); i >= 0 {
			lines[i+1] = line
		} else {
			lines = slices.Insert(lines, last, line)
		}
	}

	return []byte(strings.Join(lines, "")), nil
}
