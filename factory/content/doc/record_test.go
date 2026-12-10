// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package doc_test

import (
	"encoding/json"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"reflect"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/content/doc"
)

// golden is one Python fixture: its input and what the Python writer returned.
type golden struct {
	Message string          `json:"message"` // the Python refusal, when the case is one
	Input   json.RawMessage `json:"-"`
	Result  json.RawMessage `json:"result"`
}

// loadGolden reads every fixture pair the Python writers recorded for function.
func loadGolden(t *testing.T, function string) map[string]golden {
	t.Helper()

	fixtures := os.DirFS(filepath.Join(os.Getenv("TEST_SRCDIR"), os.Getenv("TEST_WORKSPACE"),
		"factory/content/testdata/python", function))

	inputs, err := fs.Glob(fixtures, "*.input.json")
	if err != nil || len(inputs) == 0 {
		t.Fatalf("no fixtures for %s: %v", function, err)
	}

	cases := map[string]golden{}

	for _, path := range inputs {
		var fixture golden

		name := strings.TrimSuffix(path, ".input.json")
		fixture.Input = readFixture(t, fixtures, path)

		err = json.Unmarshal(readFixture(t, fixtures, name+".output.json"), &fixture)
		if err != nil {
			t.Fatal(err)
		}

		cases[name] = fixture
	}

	return cases
}

func readFixture(t *testing.T, fixtures fs.FS, path string) []byte {
	t.Helper()

	data, err := fs.ReadFile(fixtures, path)
	if err != nil {
		t.Fatal(err)
	}

	return data
}

// pythonRefusal returns the Go error that replaces a Python refusal message.
func pythonRefusal(message string) error {
	switch message {
	case "Issue record fence must be closed":
		return doc.ErrUnclosedRecord
	case "Unsupported issue record version":
		return doc.ErrRecordVersion
	default:
		return nil
	}
}

// normalize round-trips value through JSON so numbers and maps compare equal.
func normalize(t *testing.T, value any) any {
	t.Helper()

	data, err := json.Marshal(value)
	if err != nil {
		t.Fatal(err)
	}

	var out any

	err = json.Unmarshal(data, &out)
	if err != nil {
		t.Fatal(err)
	}

	return out
}

func TestGoldenSplitRecord(t *testing.T) {
	t.Parallel()

	for name, fixture := range loadGolden(t, "split_issue_record") {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			var input struct {
				Markdown string `json:"markdown"`
			}

			err := json.Unmarshal(fixture.Input, &input)
			if err != nil {
				t.Fatal(err)
			}

			prose, values, err := doc.SplitRecord(input.Markdown)
			if fixture.Message != "" {
				if !errors.Is(err, pythonRefusal(fixture.Message)) {
					t.Errorf("SplitRecord() error = %v, want %q", err, fixture.Message)
				}

				return
			}

			var want [2]any

			err = errors.Join(err, json.Unmarshal(fixture.Result, &want))
			if err != nil || prose != want[0] || !reflect.DeepEqual(normalize(t, values), want[1]) {
				t.Errorf("SplitRecord() = %q, %v, %v, want %v", prose, values, err, want)
			}
		})
	}
}

func TestGoldenRenderBody(t *testing.T) {
	t.Parallel()

	for name, fixture := range loadGolden(t, "render_issue_body") {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			var (
				input struct {
					Record map[string]any `json:"record"`
					Body   string         `json:"body"`
				}
				want string
			)

			err := errors.Join(json.Unmarshal(fixture.Input, &input), json.Unmarshal(fixture.Result, &want))
			if err != nil {
				t.Fatal(err)
			}

			got, err := doc.RenderBody(input.Body, input.Record)
			if err != nil || got != want {
				t.Errorf("RenderBody() = %q, %v, want %q", got, err, want)
			}
		})
	}
}

func TestSplitRecordRules(t *testing.T) {
	t.Parallel()

	const (
		record  = "```json tbhbdev-record\n{\"version\": 1, \"values\": {\"k\": 2}}\n```\n"
		fenced  = "```json tbhbdev-record\n"
		closing = "\n```\n"
	)

	cases := map[string]struct {
		err   error
		in    string
		prose string
		has   bool
	}{
		"blank lines after":         {nil, "p\n" + record + "\n\n", "p\n", true},
		"prose after record":        {nil, record + "after\n", record + "after\n", false},
		"record inside outer fence": {nil, "~~~\n" + record + "~~~\n", "~~~\n" + record + "~~~\n", false},
		"other info string":         {nil, "```json\n{}\n```\n", "```json\n{}\n```\n", false},
		"values not an object": {
			doc.ErrRecordValues,
			fenced + `{"version": 1, "values": []}` + closing,
			"",
			false,
		},
		"float version": {
			doc.ErrRecordVersion,
			fenced + `{"version": 1.0, "values": {}}` + closing,
			"",
			false,
		},
		"quoted version": {
			doc.ErrRecordVersion,
			fenced + `{"version": "1", "values": {}}` + closing,
			"",
			false,
		},
		"not json": {doc.ErrRecordJSON, fenced + "nope" + closing, "", false},
	}

	for name, rule := range cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()

			prose, values, err := doc.SplitRecord(rule.in)
			if !errors.Is(err, rule.err) {
				t.Fatalf("error = %v, want %v", err, rule.err)
			}

			if rule.err == nil && (prose != rule.prose || (values != nil) != rule.has) {
				t.Errorf("SplitRecord() = %q, %v", prose, values)
			}
		})
	}
}

func TestMarkers(t *testing.T) {
	t.Parallel()

	text := "intro\r\n<!-- tbhbdev-issue:ab12 -->\r\n<!-- tbhbdev-note:c_3-d -->\n" +
		" <!-- tbhbdev-issue:indented -->\n<!-- tbhbdev-issue:a b -->\n<!-- tbhbdev-issue:x --> tail\n<!-- other:x -->"
	want := []doc.Marker{{Kind: "issue", ID: "ab12"}, {Kind: "note", ID: "c_3-d"}}

	if got := doc.Markers(text); !reflect.DeepEqual(got, want) {
		t.Errorf("Markers() = %v, want %v", got, want)
	}
}

func TestCutRecord(t *testing.T) {
	t.Parallel()

	record := "```json tbhbdev-record\n{\"version\": 1, \"values\": {}}\n```\n"

	tests := []struct {
		name, text, prose, tail string
		found                   bool
	}{
		{"no record", "# T\n\ntext\n", "# T\n\ntext\n", "", false},
		{"other fence last", "text\n\n```go\nx\n```\n", "text\n\n```go\nx\n```\n", "", false},
		{"final record", "text\n\n" + record, "text\n\n", record, true},
		{"record then blank lines", "text\n\n" + record + "\n\n", "text\n\n", record + "\n\n", true},
		{"text after record", record + "tail\n", record + "tail\n", "", false},
	}

	for _, test := range tests {
		t.Run(test.name, func(t *testing.T) {
			t.Parallel()

			prose, tail, found := doc.CutRecord(test.text)
			if prose != test.prose || tail != test.tail || found != test.found {
				t.Errorf("CutRecord = (%q, %q, %v), want (%q, %q, %v)",
					prose, tail, found, test.prose, test.tail, test.found)
			}
		})
	}
}
