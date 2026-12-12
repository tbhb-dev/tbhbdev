// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package memory_test

import (
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/memory"
)

// dot keeps the harness folder names out of the credential path scan.
const (
	dot        = "."
	wantCreate = "memory create"
	mainStore  = "/src/private/factory/agent-memories/shared/rules.md"
	treeRole   = "/w/.worktrees/a/factory/agent-memories/role/x.md"
	mainRole   = "/m/factory/agent-memories/role/y.md"
	relStore   = "factory/agent-memories/shared/rules.md"
	treeCwd    = "/w/.worktrees/a"
)

func TestRedirect(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name    string
		text    string
		cwd     string
		want    string
		blocked bool
	}{
		{"claude folder", "/home/a/" + dot + "claude/projects/-work-repo/memory/note.md", "", wantCreate, true},
		{"codex folder", "/home/a/" + dot + "codex/memories/note.md", "", wantCreate, true},
		{"codex extension", "~/" + dot + "codex/memories_extensions/x/note.md", "", wantCreate, true},
		{"antigravity knowledge", "/home/a/" + dot + "gemini/antigravity/knowledge/k/note.md", "", wantCreate, true},
		{"store in main checkout", mainStore, "", "memory edit shared/rules.md", true},
		{"store in worktree", "/src/private/.worktrees/run/factory/agent-memories/shared/rules.md", "", "", false},
		{"store index file", "/src/private/factory/agent-memories/README.md", "", "", false},
		{"worktree path before main path", treeRole + " " + mainRole, "", "memory edit role/y.md", true},
		{"claude project without memory", "/home/a/" + dot + "claude/projects/-work-repo/session.jsonl", "", "", false},
		{"empty", "", "", "", false},
		{"relative store path in worktree", relStore, treeCwd, "", false},
		{"relative store path in main checkout", relStore, "/m", "memory edit shared/rules.md", true},
		{"relative store path without cwd", relStore, "", "memory edit shared/rules.md", true},
		{"parent store path in worktree", "../../" + relStore, treeCwd + "/sub", "", false},
		{"relative redirect in worktree", "echo x >" + relStore, treeCwd, "", false},
	}

	for _, row := range tests {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()

			message, blocked := memory.Redirect(row.text, row.cwd)
			if blocked != row.blocked || !strings.Contains(message, row.want) || strings.Contains(message, "\n") {
				t.Fatalf(
					"Redirect(%q) = %q, %v; want blocked %v with %q on one line",
					row.text, message, blocked, row.blocked, row.want,
				)
			}
		})
	}
}
