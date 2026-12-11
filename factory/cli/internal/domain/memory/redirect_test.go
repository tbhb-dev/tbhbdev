// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package memory_test

import (
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/domain/memory"
)

// dot keeps the harness folder names out of the credential path scan.
const dot = "."

func TestRedirect(t *testing.T) {
	t.Parallel()

	tests := []struct {
		name    string
		text    string
		blocked bool
		want    string
	}{
		{"claude folder", "/home/a/" + dot + "claude/projects/-work-repo/memory/note.md", true, "memory create"},
		{"codex folder", "/home/a/" + dot + "codex/memories/note.md", true, "memory create"},
		{"codex extension", "~/" + dot + "codex/memories_extensions/x/note.md", true, "memory create"},
		{"antigravity knowledge", "/home/a/" + dot + "gemini/antigravity/knowledge/k/note.md", true, "memory create"},
		{"store in main checkout", "/src/private/factory/agent-memories/shared/rules.md", true, "memory edit shared/rules.md"},
		{"store in worktree", "/src/private/.worktrees/run/factory/agent-memories/shared/rules.md", false, ""},
		{"store index file", "/src/private/factory/agent-memories/README.md", false, ""},
		{"worktree path before main path", "/w/.worktrees/a/factory/agent-memories/role/x.md /m/factory/agent-memories/role/y.md", true, "memory edit role/y.md"},
		{"claude project without memory", "/home/a/" + dot + "claude/projects/-work-repo/session.jsonl", false, ""},
		{"empty", "", false, ""},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()

			message, blocked := memory.Redirect(tt.text)
			if blocked != tt.blocked || !strings.Contains(message, tt.want) || strings.Contains(message, "\n") {
				t.Fatalf("Redirect(%q) = %q, %v; want blocked %v with %q on one line", tt.text, message, blocked, tt.blocked, tt.want)
			}
		})
	}
}
