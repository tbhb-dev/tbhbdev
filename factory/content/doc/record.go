// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package doc

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"strings"
)

const (
	recordInfo    = "json tbhbdev-record"
	recordVersion = "1"
)

var (
	// ErrUnclosedRecord reports a record fence that never closes.
	ErrUnclosedRecord = errors.New("doc: record fence must be closed")
	// ErrRecordVersion reports a record whose version is not 1.
	ErrRecordVersion = errors.New("doc: unsupported record version")
	// ErrRecordValues reports a record whose values are not an object.
	ErrRecordValues = errors.New("doc: record values must be an object")
	// ErrRecordJSON reports a record fence that does not hold JSON.
	ErrRecordJSON = errors.New("doc: record is not valid JSON")
)

// fenceBlock is a fenced code block: where it starts and ends in the text and
// where its content lies between the fence lines.
type fenceBlock struct {
	info                           string
	start, bodyStart, bodyEnd, end int
	closed                         bool
}

// SplitRecord returns the prose before the record block and the record's
// values. The record is a final "json tbhbdev-record" fenced block holding
// {"version": 1, "values": {...}}; only blank lines may follow it. Without a
// record it returns markdown unchanged and nil values.
func SplitRecord(markdown string) (string, map[string]any, error) {
	block, ok := finalFence(markdown)
	if !ok || block.info != recordInfo {
		return markdown, nil, nil
	}

	if !block.closed {
		return "", nil, ErrUnclosedRecord
	}

	var envelope map[string]json.RawMessage

	err := decode([]byte(markdown[block.bodyStart:block.bodyEnd]), &envelope)
	if err != nil {
		return "", nil, err
	}

	if string(bytes.TrimSpace(envelope["version"])) != recordVersion {
		return "", nil, ErrRecordVersion
	}

	var values map[string]any

	raw := bytes.TrimSpace(envelope["values"])
	if len(raw) == 0 || raw[0] != '{' {
		return "", nil, ErrRecordValues
	}

	err = decode(raw, &values)
	if err != nil {
		return "", nil, err
	}

	return markdown[:block.start], values, nil
}

// CutRecord splits markdown at its final record block. It returns the text
// before the block and the block with the text after it, byte for byte, or
// false when the markdown does not end in a record block.
func CutRecord(markdown string) (string, string, bool) {
	block, ok := finalFence(markdown)
	if !ok || block.info != recordInfo {
		return markdown, "", false
	}

	return markdown[:block.start], markdown[block.start:], true
}

// RenderBody returns body with its record block replaced by one holding
// record, or appended when it has none. Keys are written in sorted order.
func RenderBody(body string, record map[string]any) (string, error) {
	prose, _, err := SplitRecord(body)
	if err != nil {
		return "", err
	}

	var values bytes.Buffer

	// The prefix indents every line after the first to sit under "values".
	encoder := json.NewEncoder(&values)
	encoder.SetEscapeHTML(false)
	encoder.SetIndent("  ", "  ")

	err = encoder.Encode(record)
	if err != nil {
		return "", fmt.Errorf("doc: render record: %w", err)
	}

	prefix := ""
	if prose = strings.TrimRight(prose, "\r\n"); prose != "" {
		prefix = prose + "\n\n"
	}

	payload := strings.TrimSuffix(values.String(), "\n")

	return prefix + "```" + recordInfo + "\n{\n  \"version\": " + recordVersion +
		",\n  \"values\": " + payload + "\n}\n```\n", nil
}

// decode reads one JSON value and keeps numbers exact.
func decode(data []byte, into any) error {
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.UseNumber()

	err := decoder.Decode(into)
	if err != nil {
		return fmt.Errorf("%w: %w", ErrRecordJSON, err)
	}

	return nil
}

// finalFence returns the last fenced block of text when only blank lines
// follow it. A block still open at the end of the text is returned unclosed.
func finalFence(text string) (fenceBlock, bool) {
	var (
		data    = []byte(text)
		current fenceBlock
		last    fenceBlock
		marker  string
		final   bool
	)

	for pos := 0; pos < len(data); {
		line := nextLine(data[pos:])
		end := pos + len(line)

		switch opened := fenceMarker(line); {
		case marker != "" && closesFence(line, marker):
			current.bodyEnd, current.end, current.closed = pos, end, true
			last, final, marker = current, true, ""
		case marker == "" && opened != "":
			trimmed, _ := content(line)
			marker = opened
			current = fenceBlock{
				info: strings.TrimSpace(
					trimmed[len(opened):],
				),
				start:     pos,
				bodyStart: end,
				bodyEnd:   0,
				end:       0,
				closed:    false,
			}
			final = false
		case marker == "" && len(bytes.TrimSpace(line)) > 0:
			final = false
		}

		pos = end
	}

	if marker != "" {
		current.bodyEnd, current.end = len(data), len(data)
		last, final = current, true
	}

	return last, final
}
