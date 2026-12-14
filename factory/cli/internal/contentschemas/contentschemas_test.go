// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package contentschemas_test

import (
	"errors"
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
		_, err = os.Stat(filepath.Join(dir, "factory", "cli", "schemas", "core.cue"))
		if err == nil {
			return dir
		}
	}

	t.Fatal("no checkout root above the test directory")

	return ""
}

func TestPathsFindEveryFileASelectionNames(t *testing.T) {
	t.Parallel()

	names := []string{
		"core.cue",
		"issue.cue",
		"taxonomy.cue",
		"review.cue",
		"issue-sections.cue",
		"issue-comment.work-note.cue",
		"issue.change.cue",
		"issue.chore.cue",
		"issue.decision.cue",
		"issue.defect.cue",
		"issue.epic.cue",
		"issue.feature.cue",
		"issue.imported.cue",
		"issue.incident.cue",
		"issue.initiative.cue",
		"issue.plan.cue",
		"issue.problem.cue",
		"issue.research.cue",
		"issue.spike.cue",
		"issue.task.cue",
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
		_, err := contentschemas.Paths(repoRoot(t), []string{name})
		if !errors.Is(err, contentschemas.ErrName) {
			t.Errorf("Paths(%q) error = %v, want ErrName", name, err)
		}
	}
}
