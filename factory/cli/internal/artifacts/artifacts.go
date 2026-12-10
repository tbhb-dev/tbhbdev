// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

// Package artifacts checks the golden fixtures of the shared artifacts, run
// records and issue front matter, against their versioned schemas, and reads
// them back. Tests use it to keep every reader and writer on one format.
package artifacts

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
)

// versionField names the header field that carries each artifact's version.
var versionField = map[string]string{
	"run-record":         "index_v",
	"issue-front-matter": "schema_version",
}

var frontMatter = regexp.MustCompile(`(?ms)\A---\r?\n(.*?)^---[ \t]*\r?$`)

// RunRecord is the part of an index row of one run that readers depend on.
type RunRecord struct {
	Run      string `json:"run"`
	Host     string `json:"host"`
	ExitCode *int   `json:"exit_code"`
	State    string `json:"state"`
}

// IssueNote is the front matter of an issue note.
type IssueNote struct {
	Version int
	State   string
	Title   string
}

// ReadRunRecord decodes a version 1 run record.
func ReadRunRecord(data []byte) (RunRecord, error) {
	var record RunRecord
	fields, err := document("run-record", data)
	if err == nil {
		err = json.Unmarshal(data, &record)
	}
	if err == nil && fields["index_v"] != float64(1) {
		err = fmt.Errorf("run record version %v is not 1", fields["index_v"])
	}
	return record, err
}

// ReadIssueNote decodes the version 1 front matter of an issue note.
func ReadIssueNote(data []byte) (IssueNote, error) {
	fields, err := document("issue-front-matter", data)
	if err != nil {
		return IssueNote{}, err
	}
	if fields["schema_version"] != float64(1) {
		return IssueNote{}, fmt.Errorf("issue front matter version %v is not 1", fields["schema_version"])
	}
	version, _ := fields["version"].(float64)
	state, _ := fields["state"].(string)
	title, _ := fields["title"].(string)
	return IssueNote{Version: int(version), State: state, Title: title}, nil
}

// Check validates data against the schema version its header names. The
// schema lives in root/schemas as <artifact>.v<version>.json.
func Check(root, artifact string, data []byte) error {
	fields, err := document(artifact, data)
	if err != nil {
		return err
	}
	version, ok := fields[versionField[artifact]].(float64)
	if !ok {
		return fmt.Errorf("no %s in the header", versionField[artifact])
	}
	path := filepath.Join(root, "schemas", fmt.Sprintf("%s.v%d.json", artifact, int(version)))
	raw, err := os.ReadFile(path)
	if err != nil {
		return fmt.Errorf("schema for version %v: %w", version, err)
	}
	var schema map[string]any
	if err := json.Unmarshal(raw, &schema); err != nil {
		return fmt.Errorf("%s: %w", path, err)
	}
	return validate(schema, fields, "$")
}

// document decodes an artifact into its header fields: a run record is one
// JSON object, an issue note's front matter is one "key: JSON value" per line
// where a bare word is a string.
func document(artifact string, data []byte) (map[string]any, error) {
	fields := map[string]any{}
	if artifact == "run-record" {
		return fields, json.Unmarshal(data, &fields)
	}
	match := frontMatter.FindSubmatch(data)
	if match == nil {
		return nil, errors.New("no front matter")
	}
	for line := range bytes.Lines(match[1]) {
		key, value, ok := bytes.Cut(bytes.TrimSpace(line), []byte(": "))
		if !ok {
			return nil, fmt.Errorf("front matter line %q has no value", line)
		}
		var decoded any
		if json.Unmarshal(value, &decoded) != nil {
			decoded = string(value)
		}
		fields[string(key)] = decoded
	}
	return fields, nil
}
