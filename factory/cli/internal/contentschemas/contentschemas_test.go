// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package contentschemas_test

import (
	"os"
	"path/filepath"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/contentschemas"
)

// repoRoot walks up from the test's directory to the checkout root.
func repoRoot(t *testing.T) string {
	t.Helper()

	dir, err := os.Getwd()
	if err != nil {
		t.Fatal(err)
	}

	for ; dir != filepath.Dir(dir); dir = filepath.Dir(dir) {
		if _, err := os.Stat(filepath.Join(dir, "factory", "cli", "schemas", "core.cue")); err == nil {
			return dir
		}
	}

	t.Fatal("no checkout root above the test directory")

	return ""
}

func TestPathsFindEveryFileASelectionNames(t *testing.T) {
	t.Parallel()

	names := []string{"core.cue", "issue.cue", "taxonomy.cue", "review.cue", "issue-sections.cue", "issue-comment.work-note.cue"}
	for _, issueType := range []string{
		"chore", "defect", "epic", "feature", "imported",
		"incident", "initiative", "research", "spike", "task",
	} {
		names = append(names, "issue."+issueType+".cue")
	}

	paths, err := contentschemas.Paths(repoRoot(t), names)
	if err != nil {
		t.Fatalf("Paths() error = %v", err)
	}

	for i, path := range paths {
		if filepath.Base(path) != names[i] || !filepath.IsAbs(path) {
			t.Errorf("Paths()[%d] = %q, want an absolute path to %s", i, path, names[i])
		}
	}
}

func TestPathsRefuseAnUnknownOrEscapingName(t *testing.T) {
	t.Parallel()

	for _, name := range []string{"missing.cue", "../schemas/core.cue"} {
		if _, err := contentschemas.Paths(repoRoot(t), []string{name}); err == nil {
			t.Errorf("Paths(%q) succeeded", name)
		}
	}
}
