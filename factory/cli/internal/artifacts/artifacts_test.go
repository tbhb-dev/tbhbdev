// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package artifacts_test

import (
	"io/fs"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/artifacts"
)

const root = "../../testdata/artifacts"

// fixtures lists every golden fixture and the artifact its folder names.
func fixtures(t *testing.T) map[string]string {
	t.Helper()
	found := map[string]string{}
	err := filepath.WalkDir(root, func(path string, entry fs.DirEntry, err error) error {
		rel, _ := filepath.Rel(root, path)
		if err == nil && !entry.IsDir() && !strings.HasPrefix(rel, "schemas") {
			found[path] = filepath.Dir(rel)
		}
		return err
	})
	if err != nil || len(found) < 4 {
		t.Fatalf("fixtures: %d found, err %v", len(found), err)
	}
	return found
}

func read(t *testing.T, path string) []byte {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil {
		t.Fatal(err)
	}
	return data
}

func readOwn(artifact string, data []byte) error {
	var err error
	if artifact == "run-record" {
		_, err = artifacts.ReadRunRecord(data)
	} else {
		_, err = artifacts.ReadIssueNote(data)
	}
	return err
}

// F19: a fixture validates against the schema version its header names,
// and the reader of that version accepts it.
func TestFixturesMatchTheirSchemaAndReader(t *testing.T) {
	for path, artifact := range fixtures(t) {
		data := read(t, path)
		if err := artifacts.Check(root, artifact, data); err != nil {
			t.Errorf("%s: %v", path, err)
		}
		if err := readOwn(artifact, data); err != nil {
			t.Errorf("%s: reader refused its own version: %v", path, err)
		}
	}
}

// A fixture edited to break an invariant fails the schema.
func TestBrokenInvariantFails(t *testing.T) {
	cases := map[string]struct{ artifact, from, to string }{
		"exit code not an integer": {"run-record", `"exit_code": 0`, `"exit_code": "0"`},
		"unknown state":            {"run-record", `"state": "ended"`, `"state": "paused"`},
		"run name pattern":         {"run-record", `20261208T101500Z-build-issue`, `build-issue`},
		"missing required field":   {"run-record", `"host": "host-a", `, ``},
		"extra field":              {"run-record", `"kept": false`, `"kept": false, "extra": 1`},
		"unknown version":          {"run-record", `"index_v": 1`, `"index_v": 2`},
		"issue state":              {"issue-front-matter", "state: open", "state: done"},
		"issue version zero":       {"issue-front-matter", "version: 3", "version: 0"},
		"issue title empty":        {"issue-front-matter", `title: "Shared artifacts have schema-checked fixtures"`, `title: ""`},
	}
	golden := map[string]string{
		"run-record":         filepath.Join(root, "run-record", "ended.json"),
		"issue-front-matter": filepath.Join(root, "issue-front-matter", "open.md"),
	}
	for name, c := range cases {
		t.Run(name, func(t *testing.T) {
			data := string(read(t, golden[c.artifact]))
			if !strings.Contains(data, c.from) {
				t.Fatalf("golden lacks %q", c.from)
			}
			broken := strings.Replace(data, c.from, c.to, 1)
			if artifacts.Check(root, c.artifact, []byte(broken)) == nil {
				t.Error("edited fixture still validates")
			}
		})
	}
}

func TestReadersRefuseAnotherVersion(t *testing.T) {
	if readOwn("run-record", []byte(`{"index_v": 2}`)) == nil {
		t.Error("run record reader accepted version 2")
	}
	if readOwn("issue-front-matter", []byte("---\nschema_version: 2\n---\n")) == nil {
		t.Error("issue reader accepted version 2")
	}
}

func TestScanFlagsPrivateValues(t *testing.T) {
	planted := []string{
		"runner-7.corp.example.internal",
		"ghp_" + strings.Repeat("a1", 18),
		"/home/someone/Code",
		"/Users/someone/Code",
		"Plans/2026-12-08-next.md",
		"Authorization: " + "Bearer " + strings.Repeat("ab", 8),
	}
	for _, value := range planted {
		if len(artifacts.Scan([]byte("note: "+value+"\n"))) == 0 {
			t.Errorf("scan missed %q", value)
		}
	}
}

func TestFixturesHoldNoPrivateValue(t *testing.T) {
	for path := range fixtures(t) {
		if hits := artifacts.Scan(read(t, path)); len(hits) > 0 {
			t.Errorf("%s: %v", path, hits)
		}
	}
}

func TestRunRecordAllowsPlanModelStringOrNull(t *testing.T) {
	base := string(read(t, filepath.Join(root, "run-record", "ended.json")))
	for _, field := range []string{`"plan_model": "claude-opus-4-6"`, `"plan_model": null`} {
		withPlan := strings.Replace(base, `"model": "model-a",`, `"model": "model-a", `+field+",", 1)
		if err := artifacts.Check(root, "run-record", []byte(withPlan)); err != nil {
			t.Errorf("%s: unexpected error: %v", field, err)
		}
	}
	bad := strings.Replace(base, `"model": "model-a",`, `"model": "model-a", "plan_model": 123,`, 1)
	if artifacts.Check(root, "run-record", []byte(bad)) == nil {
		t.Error("expected non-string plan_model to fail validation")
	}
}
