// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package memory_test

import (
	"context"
	"errors"
	"fmt"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/memory"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/pendingnote"
)

const (
	alpha = "alpha"
	text  = "text"
)

// fixture is a store held in memory: every file, and the records that are pending.
type fixture struct {
	entries []memory.Entry
	pending []pendingnote.Pending
}

func (f *fixture) Entries(context.Context) ([]memory.Entry, error) {
	return f.entries, nil
}

func (f *fixture) Pending(context.Context) ([]pendingnote.Pending, error) {
	return f.pending, nil
}

func newFixture() *fixture {
	return &fixture{
		entries: []memory.Entry{
			{Path: "harness/claude/hooks.md", Public: true},
			{Path: "harness/codex/sandbox.md", Public: false},
			{Path: "harness/codex/tools.md", Public: true},
			{Path: "project/alpha/notes.md", Public: false},
			{Path: "project/alpha/style.md", Public: true},
			{Path: "project/beta/notes.md", Public: false},
			{Path: "project/beta/style.md", Public: true},
			{Path: "role/coordinator/triage.md", Public: false},
			{Path: "shared/rules.md", Public: true},
			{Path: "shared/secrets.md", Public: false},
		},
		pending: nil,
	}
}

func target(harness memory.Harness, project string, account bool) memory.Target {
	return memory.Target{Harness: harness, Role: "", Project: project, Account: account, Public: false}
}

func index(t *testing.T, store *fixture, target memory.Target) map[string]string {
	t.Helper()

	files, err := memory.Index(t.Context(), store, target)
	if err != nil {
		t.Fatalf("Index(%+v) error = %v", target, err)
	}

	return files
}

func TestClaudeListsStorePathsOfEveryApplicableLayer(t *testing.T) {
	t.Parallel()

	files := index(t, newFixture(), memory.Target{
		Harness: memory.Claude, Role: "coordinator", Project: alpha, Account: false, Public: false,
	})

	want := "# Memory\n\n- harness/claude/hooks.md\n- project/alpha/notes.md\n- project/alpha/style.md\n" +
		"- role/coordinator/triage.md\n- shared/rules.md\n- shared/secrets.md\n"
	if files["MEMORY.md"] != want || len(files) != 1 {
		t.Errorf("files = %q, want only MEMORY.md = %q", files, want)
	}
}

func TestClaudeListsPendingRecordsOfTheSelectedLayers(t *testing.T) {
	t.Parallel()

	store := newFixture()
	inScope := pendingnote.Pending{Action: pendingnote.Create, Path: "project/alpha/new.md", Body: text}
	other := pendingnote.Pending{Action: pendingnote.Delete, Path: "project/beta/notes.md", Body: ""}
	store.pending = []pendingnote.Pending{inScope, other}

	files := index(t, store, memory.Target{
		Harness: memory.Claude, Role: "", Project: alpha, Account: false, Public: false,
	})

	line := fmt.Sprintf("- pending create project/alpha/new.md (%s)\n", inScope.ID())
	if !strings.HasSuffix(files["MEMORY.md"], line) || strings.Contains(files["MEMORY.md"], "beta") {
		t.Errorf("MEMORY.md = %q, want the alpha pending line last and nothing of beta", files["MEMORY.md"])
	}
}

func TestClaudeMovesPendingLinesOverTheCapToPendingFile(t *testing.T) {
	t.Parallel()

	store := newFixture()

	for i := range 45 {
		store.pending = append(store.pending, pendingnote.Pending{
			Action: pendingnote.Create, Path: fmt.Sprintf("project/alpha/n%02d.md", i), Body: text,
		})
	}

	files := index(t, store, memory.Target{
		Harness: memory.Claude, Role: "", Project: alpha, Account: false, Public: false,
	})

	shown := strings.Count(files["MEMORY.md"], "- pending ") + strings.Count(files["MEMORY.md"], "- more pending")
	if shown != 39 || !strings.Contains(files["MEMORY.md"], "- more pending: PENDING.md\n") {
		t.Errorf("MEMORY.md has %d pending lines, want 39 ending in the PENDING.md pointer", shown)
	}

	if got := strings.Count(files["PENDING.md"], "- pending "); got != 45 {
		t.Errorf("PENDING.md lists %d records, want 45", got)
	}
}

func TestPublicTargetListsOnlyPublicMemoriesAndNoPending(t *testing.T) {
	t.Parallel()

	store := newFixture()
	store.pending = []pendingnote.Pending{{Action: pendingnote.Create, Path: "project/alpha/new.md", Body: text}}

	files := index(t, store, memory.Target{
		Harness: memory.Claude, Role: "", Project: alpha, Account: false, Public: true,
	})

	want := "# Memory\n\n- harness/claude/hooks.md\n- project/alpha/style.md\n- shared/rules.md\n"
	if files["MEMORY.md"] != want {
		t.Errorf("MEMORY.md = %q, want %q", files["MEMORY.md"], want)
	}
}

func TestCodexAccountKeysPublicResourcesByProject(t *testing.T) {
	t.Parallel()

	files := index(t, newFixture(), memory.Target{
		Harness: memory.Codex, Role: "", Project: "", Account: true, Public: false,
	})

	want := "# Memories\n\n## shared\n\n- shared/rules.md\n\n## harness/codex\n\n- harness/codex/tools.md\n" +
		"\n## project/alpha\n\n- project/alpha/style.md\n\n## project/beta\n\n- project/beta/style.md\n"
	if files["memories.md"] != want {
		t.Errorf("memories.md = %q, want %q", files["memories.md"], want)
	}
}

func TestCodexProjectKeepsPrivateMemoriesUnlessTargetIsPublic(t *testing.T) {
	t.Parallel()

	target := memory.Target{Harness: memory.Codex, Role: "", Project: "beta", Account: false, Public: false}

	if got := index(t, newFixture(), target)["memories.md"]; !strings.Contains(got, "project/beta/notes.md") {
		t.Errorf("memories.md = %q, want the private beta memory", got)
	}

	target.Public = true

	if got := index(t, newFixture(), target)["memories.md"]; strings.Contains(got, "notes.md") {
		t.Errorf("memories.md = %q, want public memories only", got)
	}
}

func TestIndexRejectsTargetsTheHarnessCannotUse(t *testing.T) {
	t.Parallel()

	rejected := []struct {
		name   string
		want   error
		target memory.Target
	}{
		{"claude without a project", memory.ErrTarget, target(memory.Claude, "", false)},
		{"claude for an account", memory.ErrTarget, target(memory.Claude, alpha, true)},
		{"codex with neither", memory.ErrTarget, target(memory.Codex, "", false)},
		{"codex with both", memory.ErrTarget, target(memory.Codex, alpha, true)},
		{"an unknown harness", memory.ErrHarness, target("agy", alpha, false)},
	}

	for _, test := range rejected {
		_, err := memory.Index(t.Context(), newFixture(), test.target)
		if !errors.Is(err, test.want) {
			t.Errorf("%s: error = %v, want %v", test.name, err, test.want)
		}
	}
}
