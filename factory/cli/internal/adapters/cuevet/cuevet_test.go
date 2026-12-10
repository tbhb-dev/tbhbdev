// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package cuevet_test

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/adapters/cuevet"
)

func TestPinnedCUE(t *testing.T) {
	t.Parallel()

	runfiles := os.Getenv("TEST_SRCDIR")
	validator := cuevet.Validator{
		Binary:    filepath.Join(runfiles, os.Getenv("CONTENT_CUE")),
		SchemaDir: filepath.Dir(filepath.Join(runfiles, os.Getenv("CONTENT_CORE"))),
	}

	data, err := os.ReadFile("factory/content/testdata/record-compatibility/normalize/issue.output.json")
	if err != nil {
		t.Fatal(err)
	}

	var draft struct {
		Result json.RawMessage `json:"result"`
	}

	err = json.Unmarshal(data, &draft)
	if err != nil {
		t.Fatal(err)
	}

	files := []string{"core.cue", "issue.cue", "taxonomy.cue"}

	err = validator.Vet(t.Context(), files, "#Draft", draft.Result)
	if err != nil {
		t.Fatal(err)
	}

	invalid := bytes.Replace(draft.Result, []byte(`"schemaVersion": 1`), []byte(`"schemaVersion": 2`), 1)

	err = validator.Vet(t.Context(), files, "#Draft", invalid)
	if err == nil || !strings.Contains(err.Error(), "schemaVersion") {
		t.Errorf("Vet error = %v, want a schemaVersion diagnostic", err)
	}

	patterns, err := validator.Patterns(t.Context(), files)
	if err != nil {
		t.Fatal(err)
	}

	for _, name := range []string{"epic", "feature", "task", "defect", "ci"} {
		if patterns[name] == "" {
			t.Errorf("missing exported %s pattern", name)
		}
	}
}
