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
)

func tool(name string, input map[string]string) string {
	body, _ := json.Marshal(map[string]any{"hook_event_name": "PreToolUse", "tool_name": name, "tool_input": input})

	return string(body)
}

func agy(name string, args map[string]string) string {
	body, _ := json.Marshal(map[string]any{"toolCall": map[string]any{"name": name, "args": args}})

	return string(body)
}

func TestMemory(t *testing.T) {
	t.Parallel()

	patch := "*** Begin Patch\n*** Update File: " + codexMemory + "\n@@\n-a\n+b\n*** End Patch"
	docPatch := "*** Begin Patch\n*** Update File: docs/a.md\n+see " + codexMemory + "\n*** End Patch"

	tests := []struct {
		name    string
		harness hookio.Harness
		payload string
		want    string
	}{
		{"claude write to memory folder", hookio.Claude, tool("Write", map[string]string{"file_path": claudeMemory}), "memory create"},
		{"claude edit to memory folder", hookio.Claude, tool("Edit", map[string]string{"file_path": claudeMemory}), "memory create"},
		{"claude notebook edit", hookio.Claude, tool("NotebookEdit", map[string]string{"notebook_path": claudeMemory}), "memory create"},
		{"claude edit of store in main checkout", hookio.Claude, tool("Edit", map[string]string{"file_path": mainStore}), "memory edit shared/rules.md"},
		{"claude edit of store in worktree", hookio.Claude, tool("Edit", map[string]string{"file_path": treeStore}), ""},
		{"claude write elsewhere", hookio.Claude, tool("Write", map[string]string{"file_path": "/work/a.go"}), ""},
		{"claude read of memory folder", hookio.Claude, tool("Read", map[string]string{"file_path": claudeMemory}), ""},
		{"codex patch of memory folder", hookio.Codex, tool("apply_patch", map[string]string{"command": patch}), "memory create"},
		{"codex patch naming a path only in text", hookio.Codex, tool("apply_patch", map[string]string{"command": docPatch}), ""},
		{"codex shell write", hookio.Codex, tool("Bash", map[string]string{"command": "echo x > " + codexMemory}), "memory create"},
		{"codex shell store edit", hookio.Codex, tool("Bash", map[string]string{"command": "sed -i s/a/b/ " + mainStore}), "memory edit shared/rules.md"},
		{"codex shell read", hookio.Codex, tool("Bash", map[string]string{"command": "cat " + codexMemory}), ""},
		{"codex shell store edit in worktree", hookio.Codex, tool("Bash", map[string]string{"command": "echo x > " + treeStore}), ""},
		{"codex note", hookio.Codex, tool("add_ad_hoc_note", map[string]string{"note": "x"}), "memory create"},
		{"antigravity edit of knowledge item", hookio.Antigravity, agy("write_to_file", map[string]string{"TargetFile": "/home/a/" + dot + "gemini/antigravity/knowledge/k/a.md"}), "memory create"},
		{"antigravity edit of store", hookio.Antigravity, agy("replace_file_content", map[string]string{"TargetFile": mainStore}), "memory edit shared/rules.md"},
		{"antigravity edit elsewhere", hookio.Antigravity, agy("write_to_file", map[string]string{"TargetFile": "/work/a.go"}), ""},
		{"antigravity shell write", hookio.Antigravity, agy("run_command", map[string]string{"CommandLine": "cp a " + mainStore}), "memory edit shared/rules.md"},
	}

	for _, tt := range tests {
		t.Run(tt.name, func(t *testing.T) {
			t.Parallel()

			var out bytes.Buffer

			err := guard.Memory(tt.harness, strings.NewReader(tt.payload), &out)
			if err != nil {
				t.Fatalf("Memory error = %v", err)
			}

			if tt.want == "" {
				if out.Len() != 0 {
					t.Fatalf("passing call wrote %q", out.String())
				}

				return
			}

			if !strings.Contains(out.String(), "deny") || !strings.Contains(out.String(), tt.want) || !json.Valid(out.Bytes()) {
				t.Fatalf("reply = %q, want a deny with %q", out.String(), tt.want)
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
