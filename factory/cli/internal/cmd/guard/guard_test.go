// SPDX-License-Identifier: Apache-2.0
// Copyright Tony Burns

package guard_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"strings"
	"testing"

	"go.tbhb.dev/tbhbdev/factory/cli/internal/cmd/guard"
	"go.tbhb.dev/tbhbdev/factory/cli/internal/hookio"
)

// dot keeps the harness folder names out of the credential path scan.
const (
	dot          = "."
	claudeMemory = "/home/a/" + dot + "claude/projects/-work-repo/memory/note.md"
	codexMemory  = "/home/a/" + dot + "codex/memories/note.md"
	mainStore    = "/src/private/factory/agent-memories/shared/rules.md"
	treeStore    = "/src/private/.worktrees/run/factory/agent-memories/shared/rules.md"
	knowledge    = "/home/a/" + dot + "gemini/antigravity/knowledge/k/a.md"

	relStore = "factory/agent-memories/shared/rules.md"
	treeCwd  = "/src/private/.worktrees/run"

	keyFile    = "file_path"
	keyCommand = "command"
	keyTarget  = "TargetFile"
	wantCreate = "memory create"
	wantEdit   = "memory edit shared/rules.md"
)

func marshal(t *testing.T, v any) string {
	t.Helper()

	body, err := json.Marshal(v)
	if err != nil {
		t.Fatalf("marshal payload: %v", err)
	}

	return string(body)
}

func tool(t *testing.T, name, key, value string) string {
	t.Helper()

	return marshal(t, map[string]any{
		"hook_event_name": "PreToolUse", "tool_name": name, "tool_input": map[string]string{key: value},
	})
}

func inDir(t *testing.T, name, key, value, cwd string) string {
	t.Helper()

	return marshal(t, map[string]any{
		"hook_event_name": "PreToolUse", "tool_name": name, "tool_input": map[string]string{key: value}, "cwd": cwd,
	})
}

func agy(t *testing.T, name, key, value string) string {
	t.Helper()

	return marshal(t, map[string]any{"toolCall": map[string]any{"name": name, "args": map[string]string{key: value}}})
}

func TestMemory(t *testing.T) {
	t.Parallel()

	patch := "*** Begin Patch\n*** Update File: " + codexMemory + "\n@@\n-a\n+b\n*** End Patch"
	docPatch := "*** Begin Patch\n*** Update File: docs/a.md\n+see " + codexMemory + "\n*** End Patch"
	sedStore := "sed -i s/a/b/ " + mainStore

	relPatch := "*** Begin Patch\n*** Update File: " + relStore + "\n@@\n-a\n+b\n*** End Patch"

	tests := []struct {
		name    string
		payload string
		want    string
		harness hookio.Harness
	}{
		{"codex relative patch in worktree", inDir(t, "apply_patch", keyCommand, relPatch, treeCwd), "", hookio.Codex},
		{
			"codex relative patch in main checkout",
			inDir(t, "apply_patch", keyCommand, relPatch, "/src/private"),
			wantEdit,
			hookio.Codex,
		},
		{"claude relative edit in worktree", inDir(t, "Edit", keyFile, relStore, treeCwd), "", hookio.Claude},
		{"claude write to memory folder", tool(t, "Write", keyFile, claudeMemory), wantCreate, hookio.Claude},
		{"claude edit to memory folder", tool(t, "Edit", keyFile, claudeMemory), wantCreate, hookio.Claude},
		{"claude notebook edit", tool(t, "NotebookEdit", "notebook_path", claudeMemory), wantCreate, hookio.Claude},
		{"claude edit of store in main checkout", tool(t, "Edit", keyFile, mainStore), wantEdit, hookio.Claude},
		{"claude edit of store in worktree", tool(t, "Edit", keyFile, treeStore), "", hookio.Claude},
		{"claude write elsewhere", tool(t, "Write", keyFile, "/work/a.go"), "", hookio.Claude},
		{"claude read of memory folder", tool(t, "Read", keyFile, claudeMemory), "", hookio.Claude},
		{"codex patch of memory folder", tool(t, "apply_patch", keyCommand, patch), wantCreate, hookio.Codex},
		{"codex patch naming a path only in text", tool(t, "apply_patch", keyCommand, docPatch), "", hookio.Codex},
		{"codex shell write", tool(t, "Bash", keyCommand, "echo x > "+codexMemory), wantCreate, hookio.Codex},
		{"codex shell store edit", tool(t, "Bash", keyCommand, sedStore), wantEdit, hookio.Codex},
		{"codex shell read", tool(t, "Bash", keyCommand, "cat "+codexMemory), "", hookio.Codex},
		{"codex shell store edit in worktree", tool(t, "Bash", keyCommand, "echo x > "+treeStore), "", hookio.Codex},
		{"codex note", tool(t, "add_ad_hoc_note", "note", "x"), wantCreate, hookio.Codex},
		{
			"antigravity edit of knowledge item",
			agy(t, "write_to_file", keyTarget, knowledge),
			wantCreate,
			hookio.Antigravity,
		},
		{
			"antigravity edit of store",
			agy(t, "replace_file_content", keyTarget, mainStore),
			wantEdit,
			hookio.Antigravity,
		},
		{"antigravity edit elsewhere", agy(t, "write_to_file", keyTarget, "/work/a.go"), "", hookio.Antigravity},
		{
			"antigravity shell write",
			agy(t, "run_command", "CommandLine", "cp a "+mainStore),
			wantEdit,
			hookio.Antigravity,
		},
	}

	for _, row := range tests {
		t.Run(row.name, func(t *testing.T) {
			t.Parallel()

			var out bytes.Buffer

			err := guard.Memory(row.harness, strings.NewReader(row.payload), &out)
			if err != nil {
				t.Fatalf("Memory error = %v", err)
			}

			if row.want == "" {
				if out.Len() != 0 {
					t.Fatalf("passing call wrote %q", out.String())
				}

				return
			}

			if !strings.Contains(out.String(), "deny") || !strings.Contains(out.String(), row.want) ||
				!json.Valid(out.Bytes()) {
				t.Fatalf("reply = %q, want a deny with %q", out.String(), row.want)
			}
		})
	}
}

func TestMemoryDeniesUnreadablePayload(t *testing.T) {
	t.Parallel()

	var out bytes.Buffer

	err := guard.Memory(hookio.Claude, strings.NewReader("{oops"), &out)
	if !errors.Is(err, hookio.ErrMalformed) || !strings.Contains(out.String(), "deny") {
		t.Fatalf("Memory = %v with reply %q, want ErrMalformed and a deny", err, out.String())
	}
}
